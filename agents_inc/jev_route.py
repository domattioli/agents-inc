"""Jev rung check for Claude dispatches (optim-jev's router idea, ported to the agents-inc ladder).

Before `agents-inc dispatch` launches a Claude Worker, Jev (TypeSafe System One) is asked which model is the
least capable one that will do the task correctly. The operator's requested model is the ceiling: Jev can
only move a dispatch down the ladder, never up, so the reviewer and the D46 roster still hold.

Mode, from AGENTS_INC_JEV_ROUTE:
  off     (default) nothing is asked
  advise  Jev is asked and its pick is recorded in the run's jev_route.json; the requested model runs
  apply   as advise, and the dispatch runs on Jev's pick when it is cheaper

Fails open: no key, a network error or a malformed answer keeps the requested model and records why.
The key is TYPESAFE_API_KEY, the same variable optim-jev and jevin read. Wire format and question wording
follow optim-jev (MIT, github.com/Oqura-ai/optim-jev, src/optim_jev/tools/jev_router/policy.py).
"""
from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping

URL = os.environ.get("AGENTS_INC_JEV_URL", "https://api.typesafe.ai/v1/systemone")
JEV_MODEL = os.environ.get("AGENTS_INC_JEV_MODEL", "system-one")
JEV_USD_PER_MTOK_IN = 0.04
MODES = ("off", "advise", "apply")

# Claude rungs Jev may choose among, cheapest first. Fable is never routed: a Fable request runs as asked.
ASCENDING = ("haiku", "sonnet", "opus")
GOOD_AT = {
    "opus": "cross-module design, subtle invariants, hard debugging",
    "sonnet": "most feature work, refactors in known patterns",
    "haiku": "mechanical edits, tests, docs, renames",
}
# USD per million tokens (input, output); cache read 0.1x input, cache write 1.25x input.
PRICE = {"opus": (5.0, 25.0), "sonnet": (3.0, 15.0), "haiku": (1.0, 5.0), "fable": (15.0, 75.0)}
EFFORT_CRITERIA = {
    "low": "mechanical or well-specified: renames, small fixes, docs, boilerplate",
    "medium": "ordinary feature work in a known pattern",
    "high": "needs planning across files, or subtle logic",
}
MODEL_INSTRUCTIONS = (
    "A subagent will carry out this prompt on its own. Pick the least capable model that will do it "
    "correctly end to end. A stronger model than needed wastes money; a weaker one writes wrong code."
)
EFFORT_INSTRUCTIONS = (
    "How hard should that subagent think? Pick the lowest effort that will still get it right; more "
    "effort costs more tokens."
)
MAX_FIELD_CHARS = 6000
# A dispatch whose slots name its rung, model or fan-out is pinned: render_dispatch reads them for D48 fan-out.
PINNED_SLOTS = ("RUNG", "MODEL", "FAN_OUT")
STATE_SLOTS = ("TASK", "FILES_IN_SCOPE", "CONSTRAINTS", "SUCCESS_GATE", "CLASSIFICATION", "NOTES")

Asker = Callable[[dict, dict], dict]


class JevError(Exception):
    pass


@dataclass
class Pick:
    mode: str
    requested: str
    model: str                 # the model that runs
    jev_model: str | None      # Jev's top choice, None when not asked or failed
    source: str                # off | not-routable | pinned | jev | fallback
    effort: str | None = None  # Jev's effort, only used when the dispatch set none
    probabilities: dict[str, float] = field(default_factory=dict)
    effort_probabilities: dict[str, float] = field(default_factory=dict)
    failed: str | None = None
    jev_usage: dict | None = None

    def to_json(self) -> dict:
        return asdict(self)


def mode() -> str:
    value = (os.environ.get("AGENTS_INC_JEV_ROUTE") or "off").strip().lower()
    return value if value in MODES else "off"


def _clip(text: str, limit: int = MAX_FIELD_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n…[trimmed]…\n" + text[-half:]


def state_for(slots: Mapping[str, Any], options: tuple[str, ...]) -> dict:
    task = {k.lower(): _clip(v if isinstance(v, str) else json.dumps(v)) for k in STATE_SLOTS
            if (v := slots.get(k))}
    return {"subagent_task": task,
            "models": [{"model": m, "good_at": GOOD_AT[m], "relative_cost": PRICE[m][0]} for m in options]}


def questions_for(options: tuple[str, ...], want_effort: bool) -> dict:
    q = {"model": {"type": "choice", "instructions": MODEL_INSTRUCTIONS,
                   "criteria": {m: GOOD_AT[m] for m in options}}}
    if want_effort:
        q["effort"] = {"type": "choice", "instructions": EFFORT_INSTRUCTIONS, "criteria": dict(EFFORT_CRITERIA)}
    return q


def probabilities(answers: Mapping[str, Any], name: str, options) -> dict[str, float]:
    answer = answers.get(name)
    raw = answer.get("probabilities") if isinstance(answer, dict) else None
    if not isinstance(raw, dict):
        raise JevError(f"invalid Jev answer for {name}")
    probs = {}
    for option in options:
        v = raw.get(option, 0.0)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
            raise JevError(f"invalid Jev probability for {name}/{option}")
        probs[option] = max(0.0, float(v))
    total = sum(probs.values())
    if total <= 0:
        raise JevError(f"Jev gave no probability for {name}")
    return {k: round(v / total, 3) for k, v in sorted(probs.items(), key=lambda kv: -kv[1])}


def http_asker(state: dict, questions: dict, *, timeout: float = 30.0) -> dict:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if not key:
        raise JevError("TYPESAFE_API_KEY is not set")
    body = json.dumps({"model": JEV_MODEL, "state": state, "questions": questions}).encode("utf-8")
    req = urllib.request.Request(URL, data=body, method="POST",
                                 headers={"authorization": f"Bearer {key}", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        raise JevError(f"Jev request failed ({err.code})") from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        raise JevError(f"Jev request failed: {err}") from err
    try:
        parsed = json.loads(text)
    except ValueError as err:
        raise JevError("Jev returned malformed JSON") from err
    if not isinstance(parsed, dict) or not isinstance(parsed.get("answers"), dict):
        raise JevError("Jev response is missing answers")
    return parsed


def _usage(parsed: dict) -> dict:
    u = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
    tin = u.get("input_tokens") if isinstance(u.get("input_tokens"), int) else 0
    return {"input_tokens": tin, "output_tokens": u.get("output_tokens") or 0,
            "cost_usd": round(tin * JEV_USD_PER_MTOK_IN / 1e6, 8)}


def route(requested: str, slots: Mapping[str, Any], *, effort_set: bool, route_mode: str | None = None,
          asker: Asker | None = None, allowed_efforts: Callable[[str], tuple] | None = None) -> Pick:
    """Jev's rung for one Claude dispatch. Never raises; never returns a model above `requested`."""
    m = route_mode or mode()
    if m == "off":
        return Pick(m, requested, requested, None, "off")
    if requested not in ASCENDING:
        return Pick(m, requested, requested, None, "not-routable")
    if any(isinstance(slots.get(k), str) and slots[k].strip() for k in PINNED_SLOTS):
        return Pick(m, requested, requested, None, "pinned")  # the slots fix the rung or a Lead's fan-out
    options = ASCENDING[: ASCENDING.index(requested) + 1]
    if len(options) == 1:
        return Pick(m, requested, requested, None, "not-routable")
    questions = questions_for(options, want_effort=not effort_set)
    try:
        parsed = (asker or http_asker)(state_for(slots, options), questions)
        answers = parsed["answers"]
        probs = probabilities(answers, "model", options)
    except Exception as err:  # fail open: any Jev problem keeps the requested model
        return Pick(m, requested, requested, None, "fallback", failed=str(err)[:300])
    eprobs: dict[str, float] = {}
    if "effort" in questions:
        try:
            eprobs = probabilities(answers, "effort", EFFORT_CRITERIA)
        except JevError:
            pass
    top = next(iter(probs))
    effort = next(iter(eprobs), None)
    run = top if m == "apply" else requested
    if effort is not None and allowed_efforts is not None and effort not in allowed_efforts(run):
        effort = None
    return Pick(m, requested, run, top, "jev", effort=effort if m == "apply" else None,
                probabilities=probs, effort_probabilities=eprobs, jev_usage=_usage(parsed))


def price(model: str, usage: Mapping[str, Any]) -> float | None:
    """List-price USD of a token usage block at `model`'s rates (counterfactual re-pricing)."""
    rates = PRICE.get(model)
    if rates is None:
        return None
    pin, pout = rates
    g = lambda k: usage.get(k) or 0  # noqa: E731
    return round((g("input_tokens") * pin + g("cache_read") * pin * 0.1 + g("cache_write") * pin * 1.25
                  + g("output_tokens") * pout) / 1e6, 6)
