"""Shared validation for supervisor scout decisions (DelegateAgent scout route, D92)."""
import re

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
DECISIONS = ("granted", "trimmed", "refused")


def valid_conversation_id(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def valid_scout_decisions(conversation_id, decisions):
    """Return (decisions, None) when valid, else (None, error message)."""
    if not valid_conversation_id(conversation_id):
        return None, "scout_decisions needs a valid conversation_id"
    if not isinstance(decisions, list) or not decisions:
        return None, "scout_decisions must be a non-empty list"
    for item in decisions:
        if not isinstance(item, dict):
            return None, "invalid scout decision: each item must be an object"
        for key in ("request", "note"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                return None, "invalid scout decision: %s must be a non-empty string" % key
        if item.get("decision") not in DECISIONS:
            return None, "invalid scout decision %s" % item.get("decision")
    return decisions, None
