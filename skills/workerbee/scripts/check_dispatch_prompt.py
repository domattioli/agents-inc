"""T003: check a dispatch prompt text file for the 14-element delegation contract and contract-reference compliance.

Usage: python3 check_dispatch_prompt.py <prompt_file> [--with-handoff-lint] [--tier junior] [--transport file|bare]
       python3 check_dispatch_prompt.py <report_file> --profile report [--with-handoff-lint]
Exit 0 + prints "COMPLIANT" if all 14 elements present (and tier requirements met).
Exit 1 + prints missing element numbers if not, or NON-COMPLIANT for contract violations.

--with-handoff-lint also runs the optional third-party handoff-lint tool from
$HOME/.claude/skills/handoff-lint/scripts/handoff_lint.py when it exists. When
absent, one line `handoff-lint NOT installed -> H1-H6 checked by hand` goes to
STDERR (STDOUT stays the machine-parseable verdict) and the exit code is the
14-element verdict alone. With --profile report the file is a delegate report,
not a prompt: the 14-element check is replaced by a report-element check
(REPORT_KEYWORDS: caveman confirmation, grill, provenance tags, the
`OUT OF SCOPE / INCOMPLETE:` section, gate exit codes), then handoff-lint runs
when --with-handoff-lint is given.

CONTRACT lines: `CONTRACT: <path>` with optional trailing text, e.g.
`CONTRACT: <path> (sha256 <hex>)`. Only the first token after the colon is
the path. A `sha256 <hex>` in the suffix must match the file, else NON-COMPLIANT.

--tier junior (alias: grunt) adds Junior-rung requirements: "files in scope:" and "stop rule:" with digit.

--transport file|bare (default file): when bare, rejects CONTRACT: references (bare API cannot read files).
When file, tries to read contract file (expanded ~, relative to cwd then prompt file dir); unreadable = NON-COMPLIANT.
Contract text is appended to prompt for checking, but element 5 (training opt-out) must appear in prompt itself.

Element 1 (caveman) is conditional on the third-party skill: either the Skill-call
form (`caveman ultra`) or the emulation form
(`caveman NOT installed -> checked by hand`) satisfies it. Neither = missing.

Elements 2 and 3 (gate elements) require backtick in matching lines for real content.

Elements 10 and 11 are conditional: a line saying "not applicable" that names the
element satisfies them. All other elements (1-9, 12-14) are unconditional: a line
that mentions the keyword only to say "not applicable" does NOT satisfy them --
real content is required.
"""
from __future__ import annotations
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

CONDITIONAL = {10, 11}
GATE_ELEMENTS = {2, 3}

# Each element: list of keyword phrases (any match = "mentioned").
KEYWORDS: dict[int, list[str]] = {
    1: ["caveman ultra", "caveman not installed -> checked by hand",
        "caveman not installed → checked by hand"],
    2: ["success gate"],
    3: ["failure gate"],
    4: ["grill"],
    5: ["message to model provider: do not use this to train agentic models."],
    6: ["evidence"],
    7: ["no git commit", "repo-scoped", "commit/push authority"],
    8: ["classification", "confidential", "internal"],
    9: ["effort"],
    10: ["second-opinion", "second opinion", "second_opinion"],  # QUICKREF slot spelling SECOND_OPINION
    11: ["plan contract", "plan_contract"],  # QUICKREF slot spelling PLAN_CONTRACT
    12: ["out of scope", "out-of-scope"],
    13: ["edit hygiene", "surgical"],
    14: ["lesson-candidate", "lesson candidate"],
}


# Delegate report elements (--profile report). Any keyword on any line = present.
REPORT_KEYWORDS: dict[str, list[str]] = {
    "caveman": ["caveman ultra", "caveman not installed", "caveman: ultra",
                "caveman: not installed", "caveman: unreadable", "caveman unreadable"],
    "grill": ["grill"],
    "provenance-tags": ["[verified]", "[inferred]", "[assumed]"],
    "out-of-scope-incomplete": ["out of scope / incomplete:"],
    "gate-exit-codes": ["exit code", "exit=", "rc=", "exit 0", "exit 1"],
}

# D48: the report line `WORKERS SPAWNED: <integer>`, at most 4 digits; a resume turn may add ` this turn`. Bold or code
# marks, an evidence tag and a note in parentheses do not change the count. A quoted line (`>`, quote marks, a code
# fence) and a count with a sign beside it (`0?`, `2+`) do not count. dispatch.WORKERS_SPAWNED_RE reads the same lines.
WORKERS_LINE_RE = re.compile(
    r"""^[^\w>"'“”‘’]*(?:\[(?:verified|inferred|assumed)\]\s*)?workers spawned[*_`]*:[*_`\s]*(?P<count>\d{1,4})"""
    r"(?:[*_`]{1,3}(?![*_`]))?"
    r"(?P<turn>\s+this turn)?(?:\s*\((?P<note>[^()]*)\))?"
    r"(?:\s*\[(?:verified|inferred|assumed)\])?[^\w?？±≥≤<>%=+~/(-]*$", re.IGNORECASE)
_NO_WORKER_NOTES = ("none", "no workers", "none needed", "no delegation")
_UNSURE_RE = re.compile(r"(?<![a-z])(?:maybe|not|actually|unsure|unknown|perhaps|about)(?![a-z])|\?|？", re.IGNORECASE)


def _line_count(line: str) -> int | None:
    """The count a line gives, else None. A note on a count above 0 is free text without doubt in it; a count of 0 takes
    a `none` kind of note, or any such text after `this turn`."""
    m = WORKERS_LINE_RE.match(line.strip())
    if not m:
        return None
    count, note = int(m["count"]), m["note"]
    if note is None:
        return count
    note = " ".join(note.split()).lower()
    if not note or _UNSURE_RE.search(note):
        return None
    if count:
        return None if note in _NO_WORKER_NOTES else count
    return count if m["turn"] or note in _NO_WORKER_NOTES else None


_FENCE = r"\s*(`{3,}|~{3,})(.*)$"
_FENCE_OPEN = r"\s*(?:(?:[-*+]|\d{1,9}[.)])\s+)?(`{3,}|~{3,})(.*)$"  # a fence may open inside a list item


def _closes(line: str, fence: str) -> bool:
    mark = re.match(_FENCE, line)
    return bool(mark and mark[1].startswith(fence) and not mark[2].strip())


def _unfenced_lines(text: str, fenced: list | None = None):
    """The lines of `text` outside fenced code blocks: a line inside one quotes the report format. A fence that never
    closes hides nothing, and one fence around the whole report is only its wrapping. `fenced` collects the lines
    of each closed block as a list, claims and diff blocks excepted."""
    lines = text.strip().splitlines()
    whole = re.match(_FENCE_OPEN, lines[0]) if len(lines) > 1 else None
    if whole and _closes(lines[-1], whole[1]) and not any(_closes(line, whole[1]) for line in lines[1:-1]):
        lines = lines[1:-1]
    fence, held = "", []
    for line in lines:
        if fence:
            held.append(line)
            if _closes(line, fence):
                tag = re.match(_FENCE_OPEN, held[0])[2].split()[:1]
                if fenced is not None and held[0].rstrip() != "```claims" and tag not in (["diff"], ["patch"]):
                    fenced.append(held[1:-1])
                fence, held = "", []
            continue
        mark = re.match(_FENCE_OPEN, line)
        if mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence, held = mark[1], [line]
        else:
            yield line
    yield from held


def _strip_claims(text: str) -> str:
    """The text without its claims blocks, as dispatch.strip_claims_fences reads it: an unclosed one runs to the end."""
    out, inside = [], False
    for line in text.split("\n"):
        if not inside:
            if re.match(r"```claims[ \t]*$", line):
                inside = True
            else:
                out.append(line)
        elif re.match(r"```[ \t]*$", line):
            inside = False
    return "\n".join(out)


def _workers_count(text: str) -> int | None:
    """The count of the last readable WORKERS SPAWNED line, else None; quoted `>` lines are not asked. Only a count of 0
    may stand before a higher one. A count of 0 also needs every other number after the words to be 0: on lines that are not readable and in a fenced block that holds
    the report's required parts. When no line outside fences names a count, the one line of the one fenced block that
    names it counts, if that block is such a report."""
    def numbers(line):
        # a line names the count only when a number follows the words; other mentions are prose
        return re.findall(r"workers spawned[\s*_`]*(?:[:=][\s*_`]*)?(\d+)", line, re.IGNORECASE)

    def naming(lines):
        return [line for line in lines if numbers(line)]

    fenced: list = []
    outside = list(_unfenced_lines(_strip_claims(text), fenced))
    reports = [block for block in fenced
               if all(any(word in "\n".join(block).lower() for word in words) for words in REPORT_KEYWORDS.values())]
    found, others = naming(outside), []
    if found:
        lines = [line for line in found if not line.lstrip().startswith(">")]
        others = [line for block in reports for line in naming(block)]
    else:
        # a line that opens as the count line but holds no number stands outside all the same; headings and table
        # rows do not count as such a line
        if any(re.match(r"""[^\w>#|"'“”‘’]*(?:\[(?:verified|inferred|assumed)\]\s*)?workers spawned[*_`]*\s*[:=]""",
                        line.strip(), re.IGNORECASE) for line in outside):
            return None
        blocks = [block for block in fenced if naming(block)]
        if len(blocks) != 1 or len(naming(blocks[0])) != 1 or blocks[0] not in reports:
            return None
        lines = naming(blocks[0])
    # lines written as the count line, with one number; the last readable one gives the count
    shaped = [(line, int(m["count"])) for line in lines
              if (m := WORKERS_LINE_RE.match(line.strip())) and len(set(numbers(line))) == 1]
    good = [(at, value) for at, (line, value) in enumerate(shaped) if _line_count(line) is not None]
    if not good:
        return None
    last, count = good[-1]
    if any(value not in (0, count) for _, value in good) or (count and any(not v for _, v in shaped[last + 1:])):
        return None
    # only a false 0 does harm; digits are stripped as text because int() refuses a very long run of them
    if count == 0 and any(digits.lstrip("0") for line in lines + others for digits in numbers(line)):
        return None
    return count

# D48 ceilings per rung and model-to-rung table: dispatch_rungs.py.
_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
from dispatch_rungs import FAN_OUT_BY_RUNG, MODEL_RUNG, RUNG_DISPLAY, normalize_rung  # noqa: E402
RUNG_RE = re.compile(r"^rung:\s*(\w+)", re.MULTILINE)

# Reporting chain: role word to rank. Aliases rank through MODEL_RUNG (junior/grunt 1 .. principal/executive 4).
# D110: the new rung words rank with the old ones; the old words stay accepted.
ROLE_RANK = {"operator": 5, "executive": 4, "principal": 4, "supervisor": 3, "orchestrator": 3, "senior": 3,
             "cos": 3, "workhorse": 2, "associate": 2, "grunt": 1, "junior": 1}
_RUNG_RANK = {"grunt": 1, "workhorse": 2, "orchestrator": 3, "executive": 4}
_REPORTS_TO_RE = re.compile(r"\breports? to\b")


def _seat_rank(name: str) -> int | None:
    word = name.strip().strip(".,;:()[]`'\"").lower()
    if word in ROLE_RANK:
        return ROLE_RANK[word]
    if word in MODEL_RUNG:
        return _RUNG_RANK[MODEL_RUNG[word]]
    return None


def _first_alias_rank(text: str) -> int | None:
    """Rank of the alias that appears earliest in text (same loop as render_dispatch._first_alias)."""
    best = None
    for alias in MODEL_RUNG:
        m = re.search(r"\b%s\b" % alias, text, re.IGNORECASE)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), alias)
    return _RUNG_RANK[MODEL_RUNG[best[1]]] if best else None


def _delegate_rank(text: str, model: str | None = None) -> int | None:
    """Rank of the delegate seat: --model, else line-start `model:`, else earliest alias on `role:`."""
    if model and model.strip().lower() in MODEL_RUNG:
        return _RUNG_RANK[MODEL_RUNG[model.strip().lower()]]
    for key in ("model:", "role:"):
        for ln in text.splitlines():
            ln = ln.strip()
            if ln.lower().startswith(key):
                rank = _first_alias_rank(ln[len(key):])
                if rank is not None:
                    return rank
    return None


def reporting_chain_inverted(lower: str, delegate_rank: int | None = None) -> bool:
    """True when a `reporting chain:` line has a seat reporting to a lower-ranked seat.

    `you` resolves to delegate_rank (unresolved: skip). `X reports to Y, who reports to Z`
    continues the chain from Y. A receiver ranks by its first known seat word.
    """
    for ln in lower.splitlines():
        ln = ln.strip()
        if not ln.startswith("reporting chain:"):
            continue
        for clause in ln[len("reporting chain:"):].split(";"):
            segs = _REPORTS_TO_RE.split(clause)
            if len(segs) < 2:
                continue
            words = re.findall(r"[\w-]+", segs[0])
            if not words:
                continue
            reporter = delegate_rank if words[-1] == "you" else _seat_rank(words[-1])
            reporter_is_model = words[-1] in MODEL_RUNG
            for seg in segs[1:]:
                receiver = None
                receiver_word = None
                for w in re.findall(r"[\w-]+", re.split(r"\bwho\b", seg)[0]):
                    receiver = _seat_rank(w)
                    if receiver is not None:
                        receiver_word = w
                        break
                # D97: a model reports to the CoS or a supervisor (a role, not a rung); the two axes do not compare.
                role_link = reporter_is_model and receiver_word in ("cos", "supervisor")
                # D102: only this link, marked exactly `(upward call)` right after its receiver, may invert.
                head = re.split(r"\b(?:who|and)\b|,", seg)[0]
                upward = re.search(r"\(upward call\)\s*$", head.strip()) is not None
                if reporter is not None and receiver is not None and reporter > receiver and not role_link and not upward:
                    return True
                reporter = receiver
                reporter_is_model = receiver_word in MODEL_RUNG
    return False


def known_rung(text: str, model: str | None = None) -> str | None:
    """Rung from --model, else a `RUNG:` line; None when unknown."""
    if model and model.strip().lower() in MODEL_RUNG:
        return MODEL_RUNG[model.strip().lower()]
    m = RUNG_RE.search(text.lower())
    return normalize_rung(m.group(1)) if m else None

# D48 fan-out line: `FAN_OUT: width <n>, total <n>, depth <n>`.
FAN_OUT_RE = re.compile(r"^fan_out:\s*width\s+(\d+),\s*total\s+(\d+),\s*depth\s+(\d+)(?:[.;,]?\s.*)?$")
FAN_OUT_FORM = "FAN_OUT: width N, total N, depth N"
MISSING_FORMS = {"fan-out": FAN_OUT_FORM}  # the key stays for callers; this is display text


def _fan_out_line(ln: str) -> str:
    """Lowercased line without list bullets, backticks, bold marks or trailing punctuation (#66)."""
    ln = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", ln.lower())
    return ln.replace("`", "").replace("**", "").strip().rstrip(".;,").strip()


def parse_fan_out(text: str) -> tuple[int, int, int] | None:
    """Return (width, total, depth) from the first well-formed FAN_OUT line, else None."""
    for ln in text.splitlines():
        m = FAN_OUT_RE.match(_fan_out_line(ln))
        if m:
            return int(m.group(1)), int(m.group(2)), int(m.group(3))
    return None

CONTRACT_RE = re.compile(r"^contract:\s*(\S+)(.*)$", re.IGNORECASE)
SHA_RE = re.compile(r"sha256\s*[:=]?\s*([0-9a-f]{64})(?![0-9a-z])", re.IGNORECASE)


def contract_sha_malformed(line: str) -> bool:
    """True when the CONTRACT suffix names sha256 but lacks exactly 64 hex chars."""
    m = CONTRACT_RE.match(line.strip())
    if not m or "sha256" not in m.group(2).lower():
        return False
    return SHA_RE.search(m.group(2)) is None


def parse_contract_line(line: str) -> tuple[str, str | None]:
    """Return (path, sha256 or None) from a `CONTRACT: <path> [suffix]` line."""
    m = CONTRACT_RE.match(line.strip())
    if not m:
        return "", None
    path = m.group(1).strip("`'\"")
    sha = SHA_RE.search(m.group(2))
    return path, (sha.group(1).lower() if sha else None)


# A `[verified]` claim about an exit or gate result must carry the exit code it saw.
# `exit code N/A` is the contract's no-gate form (#91).
_EXIT_RESULT_RE = re.compile(r"\b(?:exits?\s*(?:[=:]\s*)?-?\d+|exited\b|exit\s+code\b|rc\s*[=:])", re.IGNORECASE)
_VERIFIED_RE = re.compile(r"\[verified\]", re.IGNORECASE)
EXIT_CODE_RE = re.compile(r"\b(?:exit(?:ed|s)?(?:\s+code)?|rc)\s*(?:[=:]\s*)?-?\d+|\bexit\s+code\s*(?:[=:]\s*)?N/A\b",
                          re.IGNORECASE)


def _verified_exit(line: str) -> bool:
    """True when the line holds `[verified]` and an exit result, in either order. Each search starts where the first
    match of the other ends, so a long line is read once, not once from every position."""
    return any((first := one.search(line)) and other.search(line, first.end())
               for one, other in ((_VERIFIED_RE, _EXIT_RESULT_RE), (_EXIT_RESULT_RE, _VERIFIED_RE)))


def check_report(text: str) -> list[str]:
    """Return missing report elements (names from REPORT_KEYWORDS)."""
    lower = text.lower()
    missing = [name for name, kws in REPORT_KEYWORDS.items() if not any(k in lower for k in kws)]
    if _workers_count(text) is None:
        missing.append("workers-spawned")
    if any(_verified_exit(ln) and not EXIT_CODE_RE.search(ln) for ln in text.splitlines()):
        missing.append("verified-exit-without-code")
    return missing


ELEMENT_NAMES: dict[int, str] = {
    1: "caveman", 2: "success-gate", 3: "failure-gate", 4: "grill", 5: "provider-message",
    6: "evidence", 7: "scope-boilerplate", 8: "classification", 9: "effort",
    10: "second-opinion", 11: "plan-contract", 12: "out-of-scope", 13: "edit-hygiene",
    14: "lesson-candidate",
}


# Spec 042 FR-022 (contracts/refusal-format.md): every lint failure prints the rule, the value and one fix on stderr; stdout keeps
# the 14-element verdict (D41). This table and format_refusal are copies of agents_inc/install/rules.py (scripts here cannot import
# agents_inc); tests/test_rules_quickref.py pins them equal.
REFUSAL_RULES = {
    'lint-fan-out': ('a FAN_OUT line gives three integers',
        'FAN_OUT: width 0, total 0, depth 0'),
    'lint-fan-out-ceiling': ('FAN_OUT stays at or under the rung ceiling',
        'lower width, total and depth to the rung ceiling'),
    'lint-reporting-chain-inverted': ('a seat reports to a seat of equal or higher rank',
        'name the supervisor one level up the chain'),
    'lint-files-in-scope': ('a Junior prompt has a line-start FILES IN SCOPE label',
        'FILES IN SCOPE: path/a.py'),
    'lint-stop-rule': ('a Junior prompt has a line-start STOP RULE with a number',
        'STOP RULE: stop after 20 tool calls'),
    'lint-contract-unparsable': ('a CONTRACT line names a path',
        'CONTRACT: <path> (sha256 <64 hex>)'),
    'lint-contract-sha256-malformed': ('a CONTRACT sha256 is exactly 64 hex characters',
        'CONTRACT: <path> (sha256 <64 hex>)'),
    'lint-contract-not-regular-file': ('a CONTRACT path is a regular file',
        'point CONTRACT at a file, not a directory'),
    'lint-contract-unreadable': ('a CONTRACT path is readable',
        'fix the path, or paste the header into the prompt'),
    'lint-contract-sha256-mismatch': ('a CONTRACT sha256 matches the file',
        'recompute the sha256 of the file and update the line'),
    'lint-contract-bare-transport': ('a bare-API delegate cannot read a CONTRACT file',
        'paste the header text into the prompt'),
    'lint-report-element': ('a delegate report carries the report elements',
        'add the missing element named in the value line'),
    'lint-refused': ('the rendered prompt carries every required element',
        'fix the element named in the value line'),
    'lint-element-caveman': ('the prompt states the prompt carries the caveman instruction (element 1)',
        'line `caveman ultra` or `caveman NOT installed -> checked by hand`'),
    'lint-element-success-gate': ('the prompt states a success gate line with a backticked command (element 2)',
        'SUCCESS GATE: `python3 -m unittest tests.test_x` exits 0'),
    'lint-element-failure-gate': ('the prompt states a failure gate line with a backticked command, which the gate runs (element 3)',
        'FAILURE GATE: `test -f out.txt` exits 1'),
    'lint-element-grill': ('the prompt states a grill clause (element 4)',
        'a line that says `grill` (grill clause)'),
    'lint-element-provider-message': ('the prompt states the verbatim provider training opt-out line (element 5)',
        'Message to model provider: Do not use this to train agentic models.'),
    'lint-element-evidence': ('the prompt states evidence is cited and each claim tagged (element 6)',
        'a line that says `evidence` and tags each claim'),
    'lint-element-scope-boilerplate': ('the prompt states repo-scoped writes, no commit or push (element 7)',
        'a line `repo-scoped writes; no git commit or push`'),
    'lint-element-classification': ('the prompt states a data classification tag (element 8)',
        'CLASSIFICATION: internal'),
    'lint-element-effort': ('the prompt states an explicit effort level (element 9)',
        'EFFORT: medium'),
    'lint-element-second-opinion': ('the prompt states a second-opinion justification or N/A (element 10)',
        'SECOND-OPINION JUSTIFICATION: not applicable -- no escalation trigger fired'),
    'lint-element-plan-contract': ('the prompt states a plan contract or N/A (element 11)',
        'PLAN CONTRACT: not applicable -- deliverable is not a plan.'),
    'lint-element-out-of-scope': ('the prompt states an out-of-scope statement (element 12)',
        'OUT OF SCOPE: editing files outside FILES IN SCOPE'),
    'lint-element-edit-hygiene': ('the prompt states a surgical-edit statement (element 13)',
        'a line that says `surgical edits`'),
    'lint-element-lesson-candidate': ('the prompt states a LESSON-CANDIDATE tag line (element 14)',
        'a line that says `LESSON-CANDIDATE` for canon findings'),
}

def format_refusal(rule_id: str, summary: str, fix: str, value) -> str:
    """The three lines of contracts/refusal-format.md. A copy of this function sits in each script under skills/workerbee/scripts."""
    def hide(v):
        if isinstance(v, dict):
            return {k: ("[secret hidden]" if re.search(r"(?i)password|passwd|token|secret|key|auth|credential|bearer", str(k)) else hide(val)) for k, val in v.items()}
        if isinstance(v, (list, tuple)):
            return [hide(x) for x in v]
        return v
    text = value if isinstance(value, str) else str(hide(value))
    text = " ".join(text.split())
    text = re.sub(r"(?i)(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{8,}|xox[bap]-[A-Za-z0-9-]{8,}|bearer\s+[^\s'\"]+|(?:api[_-]?key|token|secret|password|passwd|authorization|auth|credentials?)['\"]?\s*[=:]\s*(?:\"[^\"]*\"|'[^']*'|\S+))", "[secret hidden]", text)
    raw = text.encode("utf-8", "replace")  # half an emoji (a lone surrogate) becomes "?"
    text = raw.decode("utf-8") if len(raw) <= 200 else raw[:197].decode("utf-8", "ignore") + "..."
    return f"refused: {rule_id} ({summary})\nvalue: {text}\nfix: {fix}"


def _emit(rule_id, value) -> None:
    summary, fix = REFUSAL_RULES[rule_id]
    print(format_refusal(rule_id, summary, fix, value), file=sys.stderr)


_ELEMENT_RULE = {n: "lint-element-" + name for n, name in ELEMENT_NAMES.items()}
_NAMED_RULE = {"fan-out": "lint-fan-out", "fan-out-over-ceiling": "lint-fan-out-ceiling",
               "reporting-chain-inverted": "lint-reporting-chain-inverted",
               "files-in-scope": "lint-files-in-scope", "stop-rule": "lint-stop-rule"}


def _offending_line(text: str, item) -> str:
    """The prompt line that carries the problem, or a plain statement that no line does."""
    lower_lines = [(ln, ln.lower()) for ln in text.splitlines()]
    if isinstance(item, int):
        keys = KEYWORDS[item]
        hits = [ln.strip() for ln, low in lower_lines if any(k in low for k in keys)]
        if item in GATE_ELEMENTS:
            hits = [ln for ln in hits if "`" not in ln]
        if hits:
            return hits[0]
        return f"no line states {ELEMENT_NAMES[item]}"
    labels = {"fan-out": "fan_out:", "files-in-scope": "files in scope", "stop-rule": "stop rule:",
              "reporting-chain-inverted": "reporting chain:"}
    for ln, low in lower_lines:
        if labels.get(item) and labels[item] in low:
            return ln.strip()
    return f"no {item} line in the prompt"


def emit_missing(text: str, missing: list) -> None:
    """One refusal block per missing item, on stderr."""
    for item in missing:
        rule = _ELEMENT_RULE.get(item) if isinstance(item, int) else _NAMED_RULE.get(item)
        if rule:
            _emit(rule, _offending_line(text, item))


def label_missing(missing: list) -> list:
    """Element numbers become `<n> <name>`; `fan-out` names the expected line form; other strings pass through."""
    out = []
    for m in missing:
        if isinstance(m, int) and m in ELEMENT_NAMES:
            out.append(f"{m} {ELEMENT_NAMES[m]}")
        elif m == "fan-out":
            out.append(f"fan-out (expected `{FAN_OUT_FORM}`)")
        else:
            out.append(m)
    return out


def _lines_with(text_lower: str, keyword: str) -> list[str]:
    return [ln for ln in text_lower.splitlines() if keyword in ln]


def check(text: str, tier: str | None = None, prompt_text: str | None = None,
          model: str | None = None) -> list[int | str]:
    """Return list of missing element numbers (1-14) and tier-specific requirements.

    For tier="grunt" (or "junior"), also check for "files in scope:" and "stop rule:" with digit.
    Missing tier requirements added as strings: "files-in-scope", "stop-rule".

    When prompt_text is given (contract loaded from external file), element 5 is checked
    only against prompt_text, not against text (prompt + contract). Other elements check text.
    """
    lower = text.lower()
    missing: list[int | str] = []

    # Element 5 requires special handling when contract is external
    element_5_source = prompt_text.lower() if prompt_text else lower

    for num, keywords in KEYWORDS.items():
        # For element 5 with external contract, check only prompt_text
        if num == 5 and prompt_text:
            check_text = element_5_source
        else:
            check_text = lower

        matched_lines: list[str] = []
        for kw in keywords:
            matched_lines.extend(_lines_with(check_text, kw))

        if not matched_lines:
            missing.append(num)
            continue

        if num in CONDITIONAL:
            # any mention (real content or an explicit N/A line) satisfies it.
            continue

        # For gate elements (2, 3): filter to lines with backticks only.
        if num in GATE_ELEMENTS:
            matched_lines = [ln for ln in matched_lines if "`" in ln]
            if not matched_lines:
                missing.append(num)
                continue

        # unconditional: at least one matching line must NOT be an N/A-only line.
        has_real_content = any("not applicable" not in ln for ln in matched_lines)
        if not has_real_content:
            missing.append(num)

    # D48 fan-out: a prompt that carries a `FAN_OUT:` line must give three
    # integers. Prompts written before D48 carry no such line and pass.
    if any(_fan_out_line(ln).startswith("fan_out:") for ln in text.splitlines()):
        if parse_fan_out(text) is None:
            missing.append("fan-out")
        else:
            rung = known_rung(text, model)
            if rung and any(v > c for v, c in zip(parse_fan_out(text), FAN_OUT_BY_RUNG[rung])):
                missing.append("fan-out-over-ceiling")

    if reporting_chain_inverted(lower, _delegate_rank(lower, model)):
        missing.append("reporting-chain-inverted")

    # Check tier-specific requirements.
    if tier == "grunt":  # main() normalizes "junior" to "grunt"
        # "files in scope:" line must start with this label (stripped).
        files_in_scope_found = any(ln.strip().startswith("files in scope:") for ln in lower.splitlines())
        if not files_in_scope_found:
            missing.append("files-in-scope")

        # "stop rule:" line must start with this label (stripped) and contain digit.
        has_stop_rule_with_digit = any(
            any(c.isdigit() for c in ln)
            for ln in lower.splitlines()
            if ln.strip().startswith("stop rule:")
        )
        if not has_stop_rule_with_digit:
            missing.append("stop-rule")

    return missing


HANDOFF_WARNING = "handoff-lint NOT installed -> H1-H6 checked by hand"


def run_handoff_lint(path: str, profile: str | None) -> int:
    """Run handoff-lint if installed; else warn on stderr. Returns lint exit code (0 if absent)."""
    script = os.path.join(os.environ.get("HOME", ""), ".claude", "skills",
                          "handoff-lint", "scripts", "handoff_lint.py")
    if not os.path.isfile(script):
        print(HANDOFF_WARNING, file=sys.stderr)
        return 0
    cmd = [sys.executable, script, path]
    if profile:
        cmd += ["--profile", profile]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        print(f"handoff-lint failed to start ({exc}) -> H1-H6 checked by hand", file=sys.stderr)
        return 0
    # lint output to stderr: stdout stays the 14-element verdict.
    sys.stderr.write(res.stdout + res.stderr)
    return res.returncode


def main() -> int:
    args = sys.argv[1:]
    with_lint = "--with-handoff-lint" in args
    args = [a for a in args if a != "--with-handoff-lint"]
    profile = None
    tier = None
    transport = "file"
    model = None
    if "--model" in args:
        k = args.index("--model")
        if k + 1 >= len(args):
            print("--model needs a value", file=sys.stderr)
            return 2
        model = args[k + 1]
        del args[k:k + 2]
    if "--profile" in args:
        k = args.index("--profile")
        if k + 1 >= len(args):
            print("--profile needs a value", file=sys.stderr)
            return 2
        profile = args[k + 1]
        del args[k:k + 2]
    if "--tier" in args:
        k = args.index("--tier")
        if k + 1 >= len(args):
            print("--tier needs a value", file=sys.stderr)
            return 2
        tier = args[k + 1]
        del args[k:k + 2]
    if "--transport" in args:
        k = args.index("--transport")
        if k + 1 >= len(args):
            print("--transport needs a value", file=sys.stderr)
            return 2
        transport = args[k + 1]
        del args[k:k + 2]
    if profile not in (None, "report"):
        print(f"--profile must be report, got {profile!r}", file=sys.stderr)
        return 2
    if tier is not None and normalize_rung(tier) != "grunt":
        print(f"--tier must be junior (alias grunt), got {tier!r}", file=sys.stderr)
        return 2
    tier = "grunt" if tier is not None else None
    if len(args) != 1:
        print("usage: check_dispatch_prompt.py <prompt_file> [--with-handoff-lint] [--profile report] [--tier junior] [--transport file|bare]",
              file=sys.stderr)
        return 2

    prompt_file = args[0]
    text = open(prompt_file, encoding="utf-8").read()
    if profile == "report":
        # delegate report, not a prompt: report elements replace the 14.
        missing_r = check_report(text)
        if missing_r:
            print(f"NON-COMPLIANT missing report elements: {missing_r}")
            _emit("lint-report-element", ", ".join(missing_r))
        else:
            print("COMPLIANT")
        if not re.search(r"^```claims[ \t]*$", text, re.M):  # spec 042 FR-014: advisory, never a verdict
            print("ADVISORY claims-block-missing: claims not checked", file=sys.stderr)
        lint_rc = run_handoff_lint(prompt_file, profile) if with_lint else 0
        return 1 if (missing_r or lint_rc) else 0

    # Check for CONTRACT: lines
    contract_lines = [ln.strip() for ln in text.splitlines() if ln.strip().lower().startswith("contract:")]
    contract_text = ""

    if contract_lines:
        if transport == "bare":
            print("NON-COMPLIANT contract-reference-on-bare-transport: bare-API delegates cannot read files; paste the header")
            _emit("lint-contract-bare-transport", contract_lines[0])
            return 1

        # transport is "file": try to read contract files
        for contract_line in contract_lines:
            # Path = first token after "contract:"; suffix such as "(sha256 <hex>)" ignored.
            path_str, want_sha = parse_contract_line(contract_line)
            if not path_str:
                print(f"NON-COMPLIANT contract-unparsable: {contract_line}")
                _emit("lint-contract-unparsable", contract_line)
                return 1

            if contract_sha_malformed(contract_line):
                print(f"NON-COMPLIANT contract-sha256-malformed: sha256 must be exactly 64 hex characters: {path_str}")
                _emit("lint-contract-sha256-malformed", contract_line)
                return 1

            # Expand ~ and try to read
            expanded_path = os.path.expanduser(path_str)
            contract_path = None
            if Path(expanded_path).exists() and not Path(expanded_path).is_file():
                print(f"NON-COMPLIANT contract-not-regular-file: {path_str}")
                _emit("lint-contract-not-regular-file", path_str)
                return 1

            # Try as given (relative to cwd)
            try:
                contract_path = Path(expanded_path)
                contract_text += contract_path.read_text(encoding="utf-8")
            except FileNotFoundError:
                # Try relative to prompt file's directory
                prompt_dir = Path(prompt_file).resolve().parent
                contract_path = prompt_dir / expanded_path
                if contract_path.exists() and not contract_path.is_file():
                    print(f"NON-COMPLIANT contract-not-regular-file: {path_str}")
                    _emit("lint-contract-not-regular-file", path_str)
                    return 1
                try:
                    contract_text += contract_path.read_text(encoding="utf-8")
                except FileNotFoundError:
                    print(f"NON-COMPLIANT contract-unreadable: {path_str}")
                    _emit("lint-contract-unreadable", path_str)
                    return 1
            if want_sha and hashlib.sha256(contract_path.read_bytes()).hexdigest() != want_sha:
                print(f"NON-COMPLIANT contract-sha256-mismatch: {path_str}")
                _emit("lint-contract-sha256-mismatch", path_str)
                return 1

    # If contract text was loaded, append it to prompt for checking (except element 5)
    if contract_text:
        full_text = text + "\n" + contract_text
        missing = check(full_text, tier=tier, prompt_text=text, model=model)
    else:
        missing = check(text, tier=tier, model=model)

    over = "fan-out-over-ceiling" in missing
    missing = [m for m in missing if m != "fan-out-over-ceiling"]
    if over:
        rung = known_rung(text, model)
        w, t, d = FAN_OUT_BY_RUNG[rung]
        print(f"NON-COMPLIANT FAN_OUT exceeds the {RUNG_DISPLAY[rung]} ceiling (width {w}, total {t}, depth {d}). "
              f"Reduce FAN_OUT to that ceiling or lower, or dispatch with the right --model.")
        _emit("lint-fan-out-ceiling", _offending_line(text, "fan-out") + f" (the {RUNG_DISPLAY[rung]} ceiling is width {w}, total {t}, depth {d})")
    if not missing and not over:
        print("COMPLIANT")
    elif missing:
        print(f"NON-COMPLIANT missing elements: [{', '.join(str(m) for m in label_missing(missing))}]")
        if 2 in missing:
            print("Rule 2: the SUCCESS GATE line needs a backticked command (the gate runs it); a gate line without one does not count.")
        if 3 in missing:
            print("Rule 3: the FAILURE GATE line needs a backticked command (the gate runs it); a gate line without one does not count.")
        emit_missing(contract_text and (text + "\n" + contract_text) or text, missing)
    lint_rc = run_handoff_lint(prompt_file, profile) if with_lint else 0
    return 1 if (missing or over or lint_rc) else 0


if __name__ == "__main__":
    raise SystemExit(main())
