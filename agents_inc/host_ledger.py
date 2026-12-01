"""Host-side ledger: rows for delegated calls made from the host session (spec 016 DD3, DD4).

`record_hook_dispatch` turns a PostToolUse payload (Agent, Task, or a DelegateAgent MCP call)
into one dispatch row in a JSONL ledger under the user-scope state dir, never under the
project's cwd and never in SQLite. `cli` provides `append` (record a verified return with
an explicit verdict) and `pending` (list nodes still marked dispatched).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from agents_inc import ledger, native_names

_MODELS_PATH = Path(__file__).resolve().parent / "models.json"
_TASK_CAP = 80
# Every guest agent type, from the one nickname list install.hook.NATIVE_TYPES also reads (native_names is json and
# pathlib only, so this module stays import-light). The relay type is not here: its call is an ordinary host-hook row.
NATIVE_LUNA_TYPES = native_names.guest_types()
_VERDICT_MSG = ("agents-inc ledger append: --verdict pass|fail is required; "
                "a delegate self-report is not a verdict")


def host_workspace(state) -> Path:
    """Workspace dir holding the host ledger: <state>/host-ledger."""
    return Path(state) / "host-ledger"


def _models() -> dict:
    try:
        with open(_MODELS_PATH) as f:
            data = json.load(f)
        models = data.get("models", {})
        return models if isinstance(models, dict) else {}
    except Exception:
        return {}


def _tier(provider: str, model: str) -> str:
    models = _models()
    entry = models.get(model)
    if isinstance(entry, dict) and entry.get("tier"):
        return entry["tier"]
    if provider == "codex":
        for mid, info in models.items():
            if (isinstance(info, dict) and info.get("provider") == "codex"
                    and mid.endswith("-" + model) and info.get("tier")):
                return info["tier"]
    return "unknown"


def dispatch_row(payload) -> dict | None:
    """Build a Node-shaped dispatch row from a hook payload, or None when not a delegated call."""
    if not isinstance(payload, dict):
        return None
    tool_name = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    tool_use_id = payload.get("tool_use_id")
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return None
    if not isinstance(tool_use_id, str) or not tool_use_id:
        return None

    if tool_name in ("Agent", "Task"):
        subagent_type = tool_input.get("subagent_type")
        if isinstance(subagent_type, str) and subagent_type in NATIVE_LUNA_TYPES:
            return None  # `agents-inc luna begin` writes this agent's own row (spec 028 FR-026); a second one would say claude
        provider = "claude"
        response = payload.get("tool_response")
        response = response if isinstance(response, dict) else {}
        model = response.get("resolvedModel") or tool_input.get("model") or "unknown"
        task = tool_input.get("description")
    elif tool_name.endswith("__DelegateAgent"):
        provider = "codex"
        model = tool_input.get("model") or "luna"
        prompt = tool_input.get("prompt")
        lines = prompt.splitlines() if isinstance(prompt, str) else []
        task = lines[0][:_TASK_CAP] if lines else None
    else:
        return None
    if not isinstance(model, str):
        model = "unknown"
    if task is not None and not isinstance(task, str):
        task = None

    session = payload.get("session_id")
    cwd = payload.get("cwd")
    row = {
        "id": tool_use_id,
        "run_id": session if isinstance(session, str) and session else "unknown",
        "model": model,
        "tier": _tier(provider, model),
        "task": task,
        "provider": provider,
        "parent_id": None,
        "edge_type": None,
        "status": "dispatched",
        "seconds": None,
        "subscription_calls": None,
        "gate_reason": None,
        "artifact_hash": None,
        "effort": None,
        "input_tokens": None,
        "output_tokens": None,
        "cache_read": None,
        "cache_write": None,
        "files_created": None,
        "verdict": None,
        "cwd": cwd if isinstance(cwd, str) else None,
        "source": "host-hook",
        "timestamp": ledger._now_iso(),
    }
    if provider == "claude":
        agent_id = response.get("agentId")
        if isinstance(agent_id, str) and agent_id:
            row["agent_id"] = agent_id
        if response.get("status") == "completed":
            row["status"] = "returned"
            count = _token_counter(response.get("usage"))
            final_usage = {key: count(key) for key in (
                "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens",
            ) if count(key) is not None}
            if final_usage:
                # Claude's Agent result reports the last request, so keep it out of run-wide counters.
                row["final_request_usage"] = final_usage
            duration = _token_counter({"ms": response.get("totalDurationMs")})("ms")
            if duration is not None:
                row["seconds"] = duration / 1000
    else:
        decisions = tool_input.get("scout_decisions")
        if tool_input.get("conversation_id") and isinstance(decisions, list):
            row["scout_decisions"] = [
                {"request": item["request"][:_TASK_CAP], "decision": item["decision"]}
                for item in decisions if isinstance(item, dict)
                and isinstance(item.get("request"), str) and item.get("decision") in ("granted", "trimmed", "refused")
            ]
        response = payload.get("tool_response")
        if isinstance(response, dict):
            content = response.get("content")
            response = "\n".join(item.get("text", "") for item in content
                                 if isinstance(item, dict) and isinstance(item.get("text"), str)) if isinstance(content, list) else response.get("text", "")
        prefix = "scout_requests (supervisor decides each"
        if isinstance(response, str) and prefix in response:
            row["scout_requests"] = 0
            start = response.rfind(prefix)
            separator = response.find(": ", start + len(prefix))
            if separator != -1:
                try:
                    requests, _ = json.JSONDecoder().raw_decode(response[separator + 2:])
                    if isinstance(requests, list):
                        row["scout_requests"] = len(requests)
                except ValueError:
                    pass
    return row


def dispatch_run_row(spec: dict, task: str | None) -> dict:
    """Build a Node-shaped dispatch row for an `agents-inc dispatch` run; id and run_id are the run id."""
    provider = spec["kind"]
    model = spec["model"]
    first = task.strip().splitlines()[0][:_TASK_CAP] if isinstance(task, str) and task.strip() else None
    row = {
        "id": spec["run_id"],
        "run_id": spec["run_id"],
        "model": model,
        "tier": _tier(provider, model),
        "task": first,
        "provider": provider,
        "parent_id": None,
        "edge_type": None,
        "status": "dispatched",
        "seconds": None,
        "subscription_calls": None,
        "gate_reason": None,
        "artifact_hash": None,
        "effort": spec.get("effort"),
        "input_tokens": None,
        "output_tokens": None,
        "cache_read": None,
        "cache_write": None,
        "files_created": None,
        "verdict": None,
        "cwd": spec.get("cwd"),
        "source": "dispatch",
        "timestamp": ledger._now_iso(),
    }
    if spec.get("slots_sha256"):  # #131: link the row to the slots file the run was rendered from
        row["slots_sha256"] = spec["slots_sha256"]
        row["slots_path"] = spec.get("slots_path")
    return row


def _token_counter(usage):
    """count(key): usage[key] when a non-negative int, else None (never 0 for a missing count)."""
    def count(key):
        value = usage.get(key) if isinstance(usage, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
    return count


def dispatch_return_row(spec: dict) -> dict:
    """The return row of a finished `agents-inc dispatch` run (return shape of ledger.record_return). verdict: green
    pass, red fail, anything else null. Tokens come from spec["usage"]; a missing count stays null."""
    provider, model, outcome = spec["kind"], spec["model"], spec["outcome"]
    count = _token_counter(spec.get("usage"))
    return {
        "id": spec["run_id"], "run_id": spec["run_id"], "model": model, "tier": _tier(provider, model), "task": None,
        "provider": provider, "parent_id": None, "edge_type": None, "status": outcome, "seconds": None,
        "subscription_calls": None, "gate_reason": spec.get("reason"), "artifact_hash": None,
        "effort": spec.get("effort"), "input_tokens": count("input_tokens"), "output_tokens": count("output_tokens"),
        "cache_read": count("cache_read"), "cache_write": count("cache_write"), "files_created": None,
        "verdict": {"green": "pass", "red": "fail"}.get(outcome), "cwd": spec.get("cwd"), "source": "dispatch",
        "timestamp": ledger._now_iso(),
        **_measured_fields(spec),
    }


def _measured_fields(spec: dict) -> dict:
    """Spec 042 contracts/return-row.md: the measured fields of a return row, read from the run spec. Absent parts stay
    empty (old runs, refusals before a gate), so a reader of older rows sees the same keys either way."""
    scope, claims = spec.get("scope"), spec.get("claims")
    return {
        "dispatch_row_id": spec["run_id"],
        "exit_code": spec.get("exit_code"),
        "state": spec.get("state"),
        "gate_results": [{"id": g.get("id"), "argv0": (g.get("argv") or [""])[0], "state": g.get("state"),
                          "rc": g.get("rc"), "reason": g.get("reason")} for g in spec.get("gate_results") or []],
        "scope": ({"state": scope.get("state"), "foreign_count": len(scope.get("foreign") or []),
                   "in_scope_count": len(scope.get("in_scope") or []),
                   **{k: len(scope[f]) for k, f in (("unreadable_count", "unreadable"), ("unbaselined_count", "unbaselined"))
                      if scope.get(f)}} if scope else None),
        "claims": ({"state": claims.get("state"), "unsupported": claims.get("unsupported", 0),
                    "items": claims.get("items") or [], "omitted": claims.get("omitted") or [],
                    "weak": claims.get("weak") or [],
                    **({"not_checked": claims["not_checked"]} if claims.get("not_checked") else {})} if claims else None),
    }


def native_luna_dispatch_row(agent_id: str, session: str, slug: str, task: str | None, cwd: str | None,
                             snapshot: str, provider: str = "codex") -> dict:
    """Spec 028 D6: the dispatch row of one guest agent (agents-inc:luna first). id is the agent id, run_id the session
    id; snapshot is 'captured' or 'no-repo'. provider is the model's provider (spec 038: gemini, mistral, ...)."""
    row = dispatch_run_row({"kind": provider, "model": slug, "run_id": agent_id, "cwd": cwd}, task)
    return {**row, "run_id": session, "source": "native-luna", "snapshot": snapshot}


def native_luna_return_row(agent_id: str, session: str, outcome: str, usage: dict, snapshot: str,
                           changed: list[str]) -> dict:
    """The return row of one hand-back (return shape of ledger.record_return). verdict stays null: the parent verifies.
    snapshot is 'unchanged', 'changed:<n>', 'no-repo' or 'unverified'; files_created holds the first 20 changed paths."""
    count = _token_counter(usage)
    return {
        "id": agent_id, "run_id": session, "model": None, "tier": None, "task": None, "provider": None,
        "parent_id": None, "edge_type": None, "status": outcome, "seconds": None, "subscription_calls": None,
        "gate_reason": None, "effort": None, "input_tokens": count("input_tokens"),
        "output_tokens": count("output_tokens"),
        "cache_read": count("cache_read") if count("cache_read") is not None else count("cached_input_tokens"),
        "cache_write": None, "files_created": changed[:20] or None, "verdict": None, "cwd": None,
        "source": "native-luna", "snapshot": snapshot, "timestamp": ledger._now_iso(),
    }


def record_native_luna(state, row: dict) -> bool:
    """Append one native-luna row. Never raises; JSONL only."""
    try:
        _append_row(state, row)
        return True
    except Exception:
        return False


def _append_row(state, row: dict) -> None:
    d = host_workspace(state) / ".workerbees"
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "ledger.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


def record_hook_dispatch(state, payload) -> bool:
    """Append one dispatch row for a delegated-call payload. Never raises; JSONL only."""
    try:
        row = dispatch_row(payload)
        if row is None:
            return False
        _append_row(state, row)
        return True
    except Exception:
        return False


def record_codex_subagent(state, payload: dict) -> bool:
    """Record observed Codex lifecycle events without inferring acceptance or reading transcripts."""
    event = payload.get("hook_event_name")
    if event not in ("SubagentStart", "SubagentStop"):
        return False
    status = "dispatched" if event == "SubagentStart" else "returned"
    agent_id, session = payload.get("agent_id"), payload.get("session_id")
    if not status or not all(isinstance(value, str) and value for value in (agent_id, session)):
        return False
    model = payload.get("model")
    cwd = payload.get("cwd")
    agent_type = payload.get("agent_type")
    row = {
        "id": agent_id, "run_id": session, "model": model if isinstance(model, str) else None,
        "tier": _tier("codex", model) if isinstance(model, str) else None, "provider": "codex",
        "status": status, "source": "native-codex-hook", "verdict": None,
        "cwd": cwd if isinstance(cwd, str) else None,
        "agent_type": agent_type if isinstance(agent_type, str) else None, "timestamp": ledger._now_iso(),
    }
    try:
        _append_row(state, row)
        return True
    except OSError:
        return False


def _run_usage(state, run_id) -> dict:
    """usage.json that `agents-inc dispatch` wrote for run_id, else {}. Never raises."""
    try:
        for parent in (Path(state) / "dispatch-runs",):
            f = parent / str(run_id) / "usage.json"
            if f.is_file():
                data = json.loads(f.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def record_dispatch_run(state, spec: dict, task: str | None) -> bool:
    """Append one dispatch row for a launched `agents-inc dispatch` run. Never raises; JSONL only."""
    try:
        _append_row(state, dispatch_run_row(spec, task))
        return True
    except Exception:
        return False


def record_dispatch_return(state, spec: dict) -> bool:
    """Append one return row for a finished `agents-inc dispatch` run. Never raises; JSONL only."""
    try:
        _append_row(state, dispatch_return_row(spec))
        return True
    except Exception:
        return False


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agents-inc ledger")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("append", help="record a return row with an explicit verdict")
    a.add_argument("--node-id")
    a.add_argument("--verdict", choices=["pass", "fail"])
    a.add_argument("--status")
    a.add_argument("--run-id")
    a.add_argument("--seconds", type=float)
    a.add_argument("--subscription-calls", type=int)
    a.add_argument("--effort")
    a.add_argument("--input-tokens", type=int)
    a.add_argument("--output-tokens", type=int)
    a.add_argument("--cache-read", type=int)
    a.add_argument("--cache-write", type=int)
    a.add_argument("--file-created", action="append", dest="files_created")
    a.add_argument("--workspace")

    q = sub.add_parser("pending", help="list nodes still marked dispatched")
    q.add_argument("--workspace")
    return p


def cli(argv, state) -> int:
    """Run `append` or `pending`. Returns the process exit code."""
    try:
        args = _parser().parse_args(list(argv))
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    ws = Path(args.workspace) if args.workspace else host_workspace(state)

    if args.cmd == "pending":
        nodes = [n for n in ledger.load(ws).nodes.values() if n.status == "dispatched"]
        nodes.sort(key=lambda n: n.timestamp or "")
        for n in nodes:
            fields = [n.id, n.model, n.task, n.timestamp]
            print("\t".join("" if v is None else str(v).replace("\t", " ").replace("\n", " ")
                            for v in fields))
        return 0

    if args.node_id is None and args.run_id is None:
        print("agents-inc ledger append: give --node-id or --run-id", file=sys.stderr)
        return 2
    if args.verdict is None:
        print(_VERDICT_MSG, file=sys.stderr)
        return 2
    if args.node_id is None:
        args.node_id = args.run_id  # a dispatch node id is its run id
    run_id = args.run_id
    if run_id is None:
        node = ledger.load(ws).nodes.get(args.node_id)
        run_id = node.run_id if node is not None else None
    if run_id is None:
        print(f"agents-inc ledger append: no dispatch row for node {args.node_id!r} "
              "and no --run-id given", file=sys.stderr)
        return 2
    status = args.status or ("verified" if args.verdict == "pass" else "red")
    usage = _run_usage(state, args.node_id)
    for key in ("input_tokens", "output_tokens", "cache_read", "cache_write"):
        if getattr(args, key) is None and usage.get(key) is not None:
            setattr(args, key, int(usage[key]))
    ok = ledger.record_return(
        ws, node_id=args.node_id, status=status, seconds=args.seconds,
        subscription_calls=args.subscription_calls, run_id=run_id, effort=args.effort,
        input_tokens=args.input_tokens, output_tokens=args.output_tokens,
        cache_read=args.cache_read, cache_write=args.cache_write,
        files_created=args.files_created, verdict=args.verdict, store="jsonl")
    return 0 if ok else 1
