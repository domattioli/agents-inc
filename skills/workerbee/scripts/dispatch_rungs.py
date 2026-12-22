"""Shared D48 rung tables for render_dispatch.py and check_dispatch_prompt.py.

FAN_OUT_BY_RUNG: per Lead rung (width, total, depth) default and ceiling.
MODEL_RUNG: model alias to rung. LADDER: rungs low to high. ALIAS_VENDOR: model alias to vendor.
Single source; do not copy these tables.

D110: the rungs are named Principal, Senior, Associate and Junior. The stored tokens below keep the
old words so existing ledgers, settings and request files still load. RUNG_DISPLAY maps a token to its
display name; RUNG_ALIASES maps every word a caller may type to the stored token; normalize_rung() uses both.
"""
from __future__ import annotations

FAN_OUT_BY_RUNG = {
    "executive": (3, 6, 2),
    "orchestrator": (3, 6, 2),
    "workhorse": (2, 4, 1),
    "grunt": (0, 0, 0),
}
MODEL_RUNG = {
    "fable": "executive", "astra": "executive",
    "opus": "orchestrator", "sol": "orchestrator",
    "sonnet": "workhorse", "terra": "workhorse",
    "haiku": "grunt", "luna": "grunt",
}
LADDER = ("grunt", "workhorse", "orchestrator", "executive")
ALIAS_VENDOR = {
    "fable": "claude", "opus": "claude", "sonnet": "claude", "haiku": "claude",
    "astra": "codex", "sol": "codex", "terra": "codex", "luna": "codex",
}

RUNG_DISPLAY = {"executive": "Principal", "orchestrator": "Senior", "workhorse": "Associate", "grunt": "Junior"}
RUNG_ALIASES = {**{w: w for w in LADDER}, **{d.lower(): t for t, d in RUNG_DISPLAY.items()}}


def normalize_rung(word):
    """Return the stored rung token for a new or old rung word (any case), else None."""
    return RUNG_ALIASES.get(word.strip().lower()) if isinstance(word, str) else None
