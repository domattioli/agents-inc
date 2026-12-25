"""Spec 038 T043 (FR-017): the one list of guest agent nicknames. Import-light (json and pathlib only), so the agent
gate (install/hook.py), the host ledger (host_ledger.py) and the native registry (install/native.py) share it without
pulling in the installer.

Codex nicknames are fixed; free nicknames are the `nickname` fields in models.json (tests/test_native_nicknames.py keeps
each one a FREE_MODELS slug, and native.py drops any whose provider has no adapter).
"""
from __future__ import annotations

import json
from pathlib import Path

CODEX_NICKS = ("luna", "sol", "terra", "astra")
# Gemini models reached through the Antigravity CLI (`agy`) and its own Google sign-in (D118).
ANTIGRAVITY_NICKS = ("carbon", "neon", "hydrogen")
RELAY_TYPE = "agents-inc:relay"
_MODELS_PATH = Path(__file__).resolve().parent / "models.json"
_ROUTING_PATH = _MODELS_PATH.with_name("routing.json")


def free_nicknames() -> dict[str, str]:
    """Nickname -> slug for each models.json entry with a `nickname`. Raises ValueError when one nickname names two slugs."""
    try:
        models = json.loads(_MODELS_PATH.read_text(encoding="utf-8"))["models"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    out: dict[str, str] = {}
    for slug, spec in models.items():
        nick = spec.get("nickname") if isinstance(spec, dict) else None
        if isinstance(nick, str):
            if nick in out: raise ValueError(f"models.json: nickname {nick!r} names two slugs")
            out[nick] = slug
    return out


def nicknames() -> tuple[str, ...]:
    return (*CODEX_NICKS, *ANTIGRAVITY_NICKS, *free_nicknames())


def guest_types() -> frozenset[str]:
    """`agents-inc:<nickname>` for every guest agent model."""
    return frozenset(f"agents-inc:{n}" for n in nicknames())


# Issue #197: the Claude rungs that the mod registers as plain Claude subagent types, so the agent list shows the rung.
# Type name -> stored rung token (D110), whether the type is read-only, and what the rung is for. This is the only place
# with the names: to rename a type, change its key. The model is not here; claude_rungs() reads it from routing.json.
CLAUDE_RUNG_TYPES = {
    "senior": {"tier": "orchestrator", "read_only": False,
               "use": "For design, scope judgment, review and hard debugging."},
    "associate": {"tier": "workhorse", "read_only": False,
                  "use": "For edits: code, tests, docs and git work."},
    "junior": {"tier": "grunt", "read_only": True,
               "use": "For scouts, summaries and triage."},
}


def claude_rungs() -> list[dict]:
    """One row per Claude rung type, for the mod: name, model (the `claude` cell of the rung in routing.json), read_only
    and use. A rung with no Claude model is left out; an unreadable table gives no rows. Never raises.

    guest_types() does not hold these types: they are Claude subagents, so the agent gate, the auto-mode warning and the
    host ledger treat them as any other Claude subagent."""
    try:
        tiers = json.loads(_ROUTING_PATH.read_text(encoding="utf-8"))["tiers"]
        models = {name: tiers.get(spec["tier"], {}).get("claude") for name, spec in CLAUDE_RUNG_TYPES.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return [{"name": name, "model": models[name], "read_only": spec["read_only"], "use": spec["use"]}
            for name, spec in CLAUDE_RUNG_TYPES.items() if isinstance(models[name], str) and models[name]]


CHARS_PER_TOKEN = 3  # conservative for code and JSON, which tokenize worse than prose
REPLY_HEADROOM = 0.25  # the share of the window left for the reply


def context_chars(slug: str, fallback: int) -> int:
    """The prompt cap for a guest agent step: the models.json `ctx_hint` (tokens) as chars with reply headroom; `fallback`
    when the model has no usable hint. The hint is a floor the roster keeps conservative, so the cap is too."""
    try:
        hint = json.loads(_MODELS_PATH.read_text(encoding="utf-8"))["models"][slug]["ctx_hint"]
    except (OSError, ValueError, KeyError, TypeError):
        return fallback
    if isinstance(hint, bool) or not isinstance(hint, (int, float)) or hint <= 0: return fallback
    return int(hint * CHARS_PER_TOKEN * (1 - REPLY_HEADROOM))
