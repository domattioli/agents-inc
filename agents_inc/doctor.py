"""Preflight: probe each Required provider CLI; cache results; feed the router. No auth files touched."""
from __future__ import annotations
import json, re, time, uuid, os, subprocess
from pathlib import Path
from datetime import datetime
from .adapters import claude, codex, ollama
from .adapters.base import run_worker
from .keys import ENV_PATH, available_providers, REQUIRED
from .router import _TABLE, _CATALOG
from . import ledger, worker_keys
from .datafiles import repo_file

_OR_PROMPT = "Reply with exactly two lines: PONG\\nPOSITIVE\\nClassify this text as POSITIVE or NEGATIVE: I enjoyed the clear answer."

_AUTH = re.compile(r"not logged in|/login|unauthori[sz]ed|auth", re.I)

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

def probe_cli(provider: str, runner=run_worker, workspace: Path | None = None, run_id: str | None = None, *,
              governance_mode: str | None = None, gateway=None, registry=None,
              codex_executable: str | None = None) -> dict:
    gov_mode = governance_mode if governance_mode is not None else os.environ.get("WORKERBEES_GOVERNANCE", "off")
    if gov_mode not in ("off", "shadow", "enforce"):
        raise ValueError(f"Invalid WORKERBEES_GOVERNANCE mode: {gov_mode}")

    model = _TABLE["tiers"]["grunt"][provider]

    if provider == "codex" and not codex_executable:
        return {"provider": provider, "status": "WB_CLI_NOT_FOUND",
                "detail": "absolute Codex executable required", "at": _now()}

    if gov_mode == "off":
        # Original behavior: direct run with ledger calls by doctor
        cmd = claude.build_cmd(model) if provider == "claude" else codex.build_cmd(model, codex_executable)
        probe_node_id = None
        start_time = time.monotonic()
        if workspace and run_id:
            probe_node_id = uuid.uuid4().hex
            ledger.record_dispatch(workspace, node_id=probe_node_id, run_id=run_id, model=model,
                                  tier="grunt", task="probe", provider=provider,
                                  parent_id=None, edge_type="probes")
        res = runner(cmd, "reply exactly PONG")
        if probe_node_id and workspace and run_id:
            elapsed = time.monotonic() - start_time
            text = (res.output or "") + (res.stderr or "")
            if getattr(res, "note", ""):
                text = text.replace(res.note, "")
            status_str = ("failed" if (res.exit_code == 127 or "WB_CLI_NOT_FOUND" in text)
                         else "paused" if res.status == "paused"
                         else "returned" if "PONG" in res.output
                         else "blocked" if _AUTH.search(text)
                         else "failed")
            ledger.record_return(workspace, node_id=probe_node_id, status=status_str, seconds=elapsed, subscription_calls=1)
    else:
        # shadow/enforce: gateway handles ledger
        if gateway is None:
            return {"provider": provider, "status": "WB_GOVERNANCE_NO_GATEWAY",
                   "detail": "governed mode requires a gateway", "at": _now()}
        from .envelope import Envelope
        from .router import pick_model
        uid = uuid.uuid4().hex
        env = Envelope(message_id=uid, task_id=uid, parent_task_id=None, correlation_id=uid,
            sender="agent-supervisor-01", recipient="agent-doctor-01", intent="probe", operation="request",
            protocol="v1", schema="request_v1", payload={"prompt": "reply exactly PONG"},
            data_classification="public", created_at=datetime.utcnow().isoformat()+"Z")
        route = pick_model("probe", "grunt", {provider}, False)
        if route is None:
            return {"provider": provider, "status": "WB_NO_ELIGIBLE_ROUTE",
                   "detail": "no eligible route for probe", "at": _now()}
        result = gateway.dispatch(env, context={"authenticated_sender": env.sender, "run_id": run_id or uuid.uuid4().hex,
            "codex_executable": codex_executable,
            "parent_id": None, "edge_type": "probes"}, runner=runner, route=route)
        if result.status != "allowed":
            d = result.decision
            return {"provider": provider, "status": "WB_GOVERNANCE_" + result.status.upper(),
                   "detail": d.reason if d else "unknown", "at": _now()}
        res = result.worker_result

    text = (res.output or "") + (res.stderr or "")
    note = getattr(res, "note", "")
    own = text.replace(note, "") if note else text  # classify the worker's own words, not the added note
    if res.exit_code == 127 or "WB_CLI_NOT_FOUND" in text:
        status = "WB_CLI_NOT_FOUND"
    elif res.status == "paused":
        status = "WB_QUOTA_EXHAUSTED"
    elif "PONG" in res.output:
        status = "ok"
    elif _AUTH.search(own):
        status = "WB_AUTH_REQUIRED"
    else:
        status = "WB_CLI_UNSUPPORTED"
    detail = f"{own[-300:]}\n{note}" if note else text[-300:]  # the added note is never cut
    return {"provider": provider, "status": status, "detail": detail, "at": _now()}

def run(workspace: Path, providers=("claude", "codex"), runner=run_worker, *,
        governance_mode: str | None = None, gateway=None, registry=None,
        codex_executable: str | None = None) -> dict:
    run_id = uuid.uuid4().hex
    results = {p: probe_cli(p, runner=runner, workspace=workspace, run_id=run_id,
                           governance_mode=governance_mode, gateway=gateway, registry=registry,
                           codex_executable=codex_executable)
              for p in providers}
    paused = [p for p, r in results.items() if r["status"] == "WB_QUOTA_EXHAUSTED"]
    out = {"results": results, "paused": paused, "at": _now(), "epoch": time.time()}
    d = workspace / ".workerbees"; d.mkdir(parents=True, exist_ok=True)
    (d / "doctor.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out

def available(workspace: Path, env_path: Path = ENV_PATH, max_age_s: int = 3600, runner=run_worker, extra_env_paths: list | None = None, *,
              governance_mode: str | None = None, gateway=None, registry=None,
              codex_executable: str | None = None) -> set[str]:
    f = workspace / ".workerbees" / "doctor.json"
    cache = None
    if f.exists():
        try:
            cache = json.loads(f.read_text(encoding="utf-8"))
            if time.time() - float(cache.get("epoch", 0)) > max_age_s:
                cache = None
        except (json.JSONDecodeError, OSError, ValueError):
            cache = None
    if cache is None:
        cache = run(workspace, runner=runner, governance_mode=governance_mode, gateway=gateway, registry=registry,
                    codex_executable=codex_executable)
    ok_required = {p for p, r in cache["results"].items() if r["status"] == "ok"}
    avail = (available_providers(env_path, extra_env_paths=extra_env_paths) - REQUIRED) | ok_required

    # Check ollama availability: opt-in + ready + no breaker
    if os.environ.get("WORKERBEES_LOCAL") == "1":
        default_model = _TABLE.get("tiers", {}).get("grunt", {}).get("ollama")
        if default_model:
            ready_ok, _ = ollama.ready(default_model)
            if ready_ok:
                state_dir = ollama._state_dir()
                breaker_path = state_dir / "ollama.disabled"
                if not breaker_path.exists():
                    avail.add("ollama")

    return avail

def quota_paused(workspace: Path) -> list[str]:
    f = workspace / ".workerbees" / "doctor.json"
    if not f.exists():
        return []
    try:
        cache = json.loads(f.read_text(encoding="utf-8"))
        return cache.get("paused", [])
    except (json.JSONDecodeError, OSError):
        return []

def probe_openrouter_models(workspace: Path, runner=subprocess.run) -> dict:
    """Probe every cataloged OpenRouter route. Cache facts; never edit catalog."""
    script = repo_file("skills/codex-bridge/scripts/oask.sh")
    results = {}
    for model, profile in _CATALOG.items():
        if profile.get("provider") != "openrouter":
            continue
        env = worker_keys.env_for(None)
        env["MODEL"] = model
        started = time.monotonic()
        try:
            proc = runner(["/bin/zsh", str(script), "--raw", _OR_PROMPT], capture_output=True,
                          text=True, timeout=240, env=env)
            text = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            low = text.lower()
            if "429" in low or "quota" in low or "rate limit" in low:
                status = "quota"
            elif proc.returncode == 0 and "PONG" in (proc.stdout or "") and "POSITIVE" in (proc.stdout or ""):
                status = "probed_ok"
            else:
                status = "probed_fail"
            detail = text[-300:]
        except subprocess.TimeoutExpired:
            status, detail = "probed_fail", "timeout"
        results[model] = {"status": status, "detail": detail,
                          "seconds": round(time.monotonic() - started, 3), "at": _now()}
    out = {"results": results, "at": _now(), "epoch": time.time()}
    target = workspace / ".workerbees" / "model_probes.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out
