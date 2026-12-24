"""Governance gateway: validate, authorize, reserve, invoke, audit in one pass."""
from __future__ import annotations
import os, uuid, hashlib, json, logging, time
from pathlib import Path
from dataclasses import dataclass
from typing import Optional, Dict, Any
from datetime import datetime, timezone

from agents_inc.envelope import Envelope, Decision, validate, canonical_hash
from agents_inc.registry import Registry, RegistryError
from agents_inc.policy import evaluate, PolicyError
from agents_inc.control import Control, ControlError
from agents_inc.ledger import record_dispatch, record_return, record_output
from agents_inc import artifacts as _artifacts
from agents_inc.router import Route
from agents_inc.adapters import base, claude, codex

logger = logging.getLogger(__name__)


class GatewayError(Exception):
    """Gateway initialization or configuration error."""
    pass


@dataclass
class GatewayResult:
    status: str  # allowed|denied|blocked|duplicate|conflict|envelope_invalid
    decision: Optional[Decision]
    worker_result: Optional[base.WorkerResult]
    node_id: str
    decision_recorded: bool


class Gateway:
    """Dispatch requests through governance checks with audit trail."""

    def __init__(self, workspace: Path, registry: Optional[Registry] = None,
                 control: Optional[Control] = None, mode: Optional[str] = None):
        self.workspace = Path(workspace).resolve()
        self.mode = mode or os.environ.get("WORKERBEES_GOVERNANCE", "off")

        if self.mode not in ("off", "shadow", "enforce"):
            raise GatewayError(f"Invalid WORKERBEES_GOVERNANCE mode: {self.mode}")

        self.registry = registry
        self.control = control or Control(self.workspace)
        base_dir = Path(__file__).resolve().parent
        self.protocols = {"v1": {}, "agents_inc": {}, "workerbees": {}}
        self.catalog = json.loads((base_dir / "models.json").read_text(encoding="utf-8")).get("models", {})

        if self.mode == "enforce" and not self.registry:
            raise GatewayError("enforce mode requires registry")

    def dispatch(self, envelope: Envelope, *, context: Dict[str, Any],
                 runner=base.run_worker, route: Route) -> GatewayResult:
        """Validate → authorize → reserve → invoke → audit. Never raises."""
        node_id = str(uuid.uuid4())
        run_id = context.get("run_id", str(uuid.uuid4()))

        # Step 1: Sender check
        auth_sender = context.get("authenticated_sender")
        if auth_sender is not None and auth_sender != envelope.sender:
            decision = Decision(False, uuid.uuid4().hex, "SENDER_MISMATCH", "Authenticated sender != envelope sender", "1.0", [])
            # Compute envelope hash defensively (envelope not yet fully validated)
            try:
                envelope_hash = canonical_hash(envelope)
            except Exception:
                envelope_hash = ""
            # Record decision in shadow/enforce modes, fail closed
            if self.mode in ("shadow", "enforce"):
                try:
                    recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
                except ControlError:
                    recorded = False
            else:
                recorded = False
            return GatewayResult(status="denied", decision=decision, worker_result=None, node_id=node_id, decision_recorded=recorded)

        # Step 2: Validate envelope
        errors = validate(envelope, self.protocols)
        if envelope.protocol not in self.protocols:
            errors.append(f"Unknown protocol '{envelope.protocol}'")
        expected_schema = f"{envelope.operation}_v1"
        if envelope.schema != expected_schema:
            errors.append(f"Schema '{envelope.schema}' does not match operation '{envelope.operation}'")
        if envelope.operation == "request" and not isinstance(envelope.payload.get("prompt"), str):
            errors.append("request_v1 payload requires string prompt")
        if errors:
            decision = Decision(False, uuid.uuid4().hex, "ENVELOPE_INVALID", errors[0], "1.0", [])
            recorded = False
            if self.mode in ("shadow", "enforce"):
                try:
                    recorded = self.control.record_decision(decision, run_id, node_id, "", envelope.sender, envelope.recipient, envelope.operation)
                except ControlError:
                    pass
            return GatewayResult(status="envelope_invalid", decision=decision, worker_result=None, node_id=node_id, decision_recorded=recorded)

        envelope_hash = canonical_hash(envelope)

        # Step 3: Replay check
        if self.mode in ("shadow", "enforce"):
            try:
                replay_result = self.control.claim_replay(envelope.message_id, envelope_hash)
                if getattr(replay_result, "state", None) not in {"new", "error", "duplicate", "conflict"}:
                    replay_result = self.control.check_replay(envelope.message_id, envelope_hash)
                if replay_result.state == "error":
                    if self.mode == "enforce":
                        return GatewayResult(status="blocked", decision=Decision(False, node_id, "AUDIT_UNAVAILABLE", "Control layer unavailable", "1.0", []), worker_result=None, node_id=node_id, decision_recorded=False)
                elif replay_result.state == "duplicate":
                    return GatewayResult(status="duplicate", decision=Decision(True, node_id, "DUPLICATE", "Same message ID and hash", "1.0", []), worker_result=None, node_id=node_id, decision_recorded=False)
                elif replay_result.state == "conflict":
                    decision = Decision(False, uuid.uuid4().hex, "REPLAY_CONFLICT", f"Message ID exists with different hash: {replay_result.reason}", "1.0", ["replay_check"])
                    recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
                    return GatewayResult(status="conflict", decision=decision, worker_result=None, node_id=node_id, decision_recorded=recorded)
            except ControlError:
                if self.mode == "enforce":
                    return GatewayResult(status="blocked", decision=Decision(False, node_id, "AUDIT_UNAVAILABLE", "Control layer unavailable", "1.0", []), worker_result=None, node_id=node_id, decision_recorded=False)

        # Step 4: Policy evaluation
        decision = None
        if self.mode in ("shadow", "enforce"):
            if not self.registry:
                decision = Decision(False, node_id, "NO_REGISTRY", "Registry required", "1.0", [])
            else:
                trusted_context = dict(context)
                trusted_context["now"] = datetime.now(timezone.utc)
                durable_used = self.control.used(run_id)
                trusted_context["budget_used"] = durable_used if isinstance(durable_used, dict) else context.get("budget_used", {})
                try:
                    durable_limits = self.control.record_run_budget(run_id, envelope.budget)
                except ControlError:
                    if self.mode == "enforce":
                        return GatewayResult("blocked", Decision(False, node_id, "AUDIT_UNAVAILABLE", "Run budget unavailable", "1.0", []), None, node_id, False)
                    durable_limits = envelope.budget
                trusted_context["budget_limits"] = durable_limits if isinstance(durable_limits, dict) else envelope.budget
                approval_id = envelope.security.get("approval_id")
                trusted_context["approval_valid"] = bool(approval_id) and self.control.approval_binds(
                    approval_id, envelope.intent, envelope.security.get("resource", ""),
                    envelope.security.get("artifact_hash", ""), datetime.now(timezone.utc).isoformat())
                decision = evaluate(trusted_context, envelope, self.registry)
        else:
            decision = Decision(True, node_id, "ALLOWED", "Off mode", "1.0", [])

        if decision and not decision.decision_id:
            decision.decision_id = uuid.uuid4().hex

        def stop(status: str, code: str, reason: str) -> GatewayResult:
            """End an allowed run before the call. Its audit row gets the real cause; a shadow denial keeps its own row."""
            stopped = Decision(False, decision.decision_id if decision.allowed else uuid.uuid4().hex, code, reason,
                               decision.policy_version, decision.checked_rules)
            try:
                recorded = self.control.record_decision(stopped, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            except ControlError:
                recorded = False
            return GatewayResult(status, stopped, None, node_id, recorded)

        # Step 5: Record decision
        decision_recorded = False
        if self.mode in ("shadow", "enforce"):
            try:
                decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            except ControlError:
                pass
            if self.mode == "enforce" and not decision_recorded:
                if decision.allowed:
                    return stop("blocked", "AUDIT_UNAVAILABLE", "Decision could not be recorded")
                return GatewayResult(status="blocked", decision=decision, worker_result=None, node_id=node_id, decision_recorded=False)

        # Step 6: Authorization check
        if not decision.allowed:
            if self.mode == "enforce":
                return GatewayResult(status="denied", decision=decision, worker_result=None, node_id=node_id, decision_recorded=decision_recorded)

        # Step 7: Provider registry check
        if self.registry and route:
            prov = self.registry.provider_for(envelope.recipient)
            if prov is not None and prov != route.provider:
                decision.allowed = False
                decision.reason_code = "ROUTE_PROVIDER_MISMATCH"
                decision.reason = f"Provider mismatch: registry {prov} vs route {route.provider}"
                if self.mode in ("shadow", "enforce"):
                    decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
                return GatewayResult(status="denied", decision=decision, worker_result=None, node_id=node_id, decision_recorded=decision_recorded)

        # Provider executability precedes catalog resolution.
        if route.provider not in ("claude", "codex"):
            decision.allowed = False
            decision.reason_code = "PROVIDER_NOT_EXECUTABLE"
            decision.reason = f"Provider {route.provider} not executable"
            if self.mode in ("shadow", "enforce"):
                decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            return GatewayResult("denied", decision, None, node_id, decision_recorded)

        # Route identity comes from the immutable catalog in governed lanes.
        profile = self.catalog.get(route.model)
        if self.mode in ("shadow", "enforce") and (not profile or profile.get("provider") != route.provider or profile.get("tier") != route.tier):
            decision.allowed = False
            decision.reason_code = "ROUTE_NOT_CATALOGED"
            decision.reason = "Route model/provider/tier does not match trusted catalog"
            if self.mode in ("shadow", "enforce"):
                decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            return GatewayResult("denied", decision, None, node_id, decision_recorded)
        if self.mode in ("shadow", "enforce") and route.tier == "executive" and not context.get("gate_reason"):
            decision.allowed = False
            decision.reason_code = "FRONTIER_GATE_REQUIRED"
            decision.reason = "Frontier route requires trusted gate reason"
            if self.mode in ("shadow", "enforce"):
                decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            return GatewayResult("denied", decision, None, node_id, decision_recorded)

        # Step 8: Provider validation
        if route.provider not in ("claude", "codex"):
            decision = Decision(False, node_id, "PROVIDER_NOT_EXECUTABLE", f"Provider {route.provider} not executable", "1.0", decision.checked_rules if decision else [])
            if self.mode in ("shadow", "enforce"):
                decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
            return GatewayResult(status="denied", decision=decision, worker_result=None, node_id=node_id, decision_recorded=decision_recorded)

        # Step 9: Check cancellation before reserve
        if self.mode in ("shadow", "enforce"):
            try:
                if self.control.is_cancelled(run_id):
                    return stop("cancelled", "CANCELLED", "Run is cancelled")
            except ControlError:
                pass

        # Step 10: Reserve budget
        if self.mode in ("shadow", "enforce"):
            try:
                limits = envelope.budget if self.mode == "enforce" else {}
                reserved = self.control.reserve_bounded(run_id, node_id, calls=1, seconds=0.0,
                    max_calls=limits.get("max_calls"), max_seconds=limits.get("max_seconds"))
                if not reserved:
                    used, max_calls, max_seconds = self.control.used(run_id), limits.get("max_calls"), limits.get("max_seconds")
                    if (max_calls is not None and used["calls"] + 1 > max_calls) or (max_seconds is not None and used["seconds"] > max_seconds):
                        return stop("blocked", "BUDGET_EXCEEDED", "Run budget is used up")
                    return stop("blocked", "run_busy", "Another governed run is active in this workspace")
            except ControlError:
                if self.mode == "enforce":
                    return stop("blocked", "AUDIT_UNAVAILABLE", "Budget could not be reserved")

        # Step 11: Check cancellation before invoke
        if self.mode in ("shadow", "enforce"):
            try:
                if self.control.is_cancelled(run_id):
                    try:
                        self.control.release(run_id, node_id)
                    except ControlError:
                        pass
                    return stop("cancelled", "CANCELLED", "Run is cancelled")
            except ControlError:
                pass

        # Step 12: Check deadline
        timeout_arg = None
        if envelope.deadline:
            try:
                deadline_dt = datetime.fromisoformat(envelope.deadline.replace('Z', '+00:00'))
                if deadline_dt.tzinfo is None:
                    deadline_dt = deadline_dt.replace(tzinfo=timezone.utc)
                now_dt = datetime.now(timezone.utc)
                if now_dt:
                    rem = (deadline_dt - now_dt).total_seconds()
                    if rem <= 0:
                        if self.mode in ("shadow", "enforce"):
                            try:
                                self.control.release(run_id, node_id)
                            except ControlError:
                                pass
                        decision.allowed = False
                        decision.reason_code = "EXPIRED"
                        decision.reason = "Envelope deadline expired"
                        expired_decision = decision
                        if self.mode in ("shadow", "enforce"):
                            decision_recorded = self.control.record_decision(decision, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
                        return GatewayResult(status="denied", decision=expired_decision, worker_result=None, node_id=node_id, decision_recorded=decision_recorded)
                    max_sec = envelope.budget.get("max_seconds", 300) if envelope.budget else 300
                    timeout_arg = int(min(rem, max_sec))
            except (ValueError, TypeError, AttributeError):
                if self.mode in ("shadow", "enforce"):
                    self.control.release_lease(run_id)
                invalid = Decision(False, decision.decision_id, "INVALID_DEADLINE", "Deadline is invalid", "1.0", decision.checked_rules)
                if self.mode in ("shadow", "enforce"):
                    decision_recorded = self.control.record_decision(invalid, run_id, node_id, envelope_hash, envelope.sender, envelope.recipient, envelope.operation)
                return GatewayResult("denied", invalid, None, node_id, decision_recorded)

        # Step 13: Record dispatch to ledger
        try:
            record_dispatch(self.workspace, node_id=node_id, run_id=run_id, model=route.model, tier=route.tier, task=envelope.intent, provider=route.provider, parent_id=context.get("parent_id"), edge_type=context.get("edge_type"), gate_reason=context.get("gate_reason"), artifact_hash=context.get("artifact_hash"), artifact_size=context.get("artifact_size", 0))
        except Exception:
            pass

        # Step 14: Invoke worker
        started_at = time.monotonic()
        try:
            if route.provider == "claude":
                cmd = claude.build_cmd(route.model)
            elif route.provider == "codex":
                executable = context.get("codex_executable")
                if not executable or not Path(executable).is_absolute():
                    raise ValueError("WB_CLI_NOT_FOUND: resolved Codex executable required")
                cmd = codex.build_cmd(route.model, str(executable), context.get("cwd"), context.get("effort", "medium"))
            else:
                raise ValueError(f"Unknown provider: {route.provider}")

            if timeout_arg is not None:
                worker_result = runner(cmd, envelope.payload.get("prompt", ""), cwd=context.get("cwd"), timeout=timeout_arg)
            else:
                worker_result = runner(cmd, envelope.payload.get("prompt", ""), cwd=context.get("cwd"))
        except Exception as e:
            worker_result = base.WorkerResult("failed", "", str(e), 1)
        except BaseException:  # Ctrl-C: the run ends here, so the next run must not find the workspace busy
            if self.mode in ("shadow", "enforce"):
                self.control.release_lease(run_id)
            raise
        elapsed = time.monotonic() - started_at
        if self.mode in ("shadow", "enforce"):
            self.control.commit_usage(run_id, node_id, elapsed)

        # Step 15: Record return to ledger
        try:
            record_return(self.workspace, node_id=node_id, status=worker_result.status, seconds=elapsed, subscription_calls=1)
        except Exception:
            pass

        # Step 16: Store artifact only if output non-empty
        if worker_result.status in ("returned", "paused") and worker_result.output:
            # C3 (specs/006 S5.1): capture bytes when WORKERBEES_ARTIFACTS=local, always
            # bind the hash to the node (node_artifact); unchanged replay-key path below.
            output_bytes = worker_result.output.encode("utf-8")
            if os.environ.get("WORKERBEES_ARTIFACTS", "local") == "local":
                cap = _artifacts.capture(self.workspace, output_bytes)
                output_hash = cap.sha256
            else:
                output_hash = hashlib.sha256(output_bytes).hexdigest()
            record_output(self.workspace, node_id=node_id, sha256=output_hash, size=len(output_bytes), role="output")
            try:
                self.control.store_artifact(envelope.message_id, envelope_hash, output_hash)
            except ControlError:
                pass

        if self.mode in ("shadow", "enforce"):
            self.control.release_lease(run_id)

        return GatewayResult(status="allowed", decision=decision, worker_result=worker_result, node_id=node_id, decision_recorded=decision_recorded)
