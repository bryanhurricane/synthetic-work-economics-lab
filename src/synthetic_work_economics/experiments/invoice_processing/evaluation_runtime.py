"""Controlled case routing through the established invoice workflow classes.

This module contains no evaluation recipes. Formal calls are guarded by the
frozen lifecycle identity; tests use an explicitly development-fixture run.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from .behavioral import assess_initial_behavior, assessment_to_dict
from .contracts import (
    Decision,
    EventLog,
    InvoiceInput,
    WorkflowOutput,
    contract_from_dict,
    contract_to_dict,
)
from .evaluation_lifecycle import (
    EvaluationCoordinator,
    EvaluationLifecycle,
    EvaluationStore,
    LifecycleError,
    LifecycleStage,
)
from .rules import calculate_financial_exposure
from .scoring import score_workflow_output
from .verification import validate_workflow_output
from .grounding import ground_workflow_output
from .workflows import AgentAssistedWorkflow, ManualWorkflow, RetryPolicy, WorkflowRun
from .ollama_workflow import application_revision_metadata
from .measurement import (
    INFERENCE_COST_BASIS_LOCAL_COMPUTE,
    INFERENCE_COST_BASIS_TOKEN_PRICING,
    INFERENCE_COST_BASIS_UNKNOWN,
    LocalComputeCostAssumptions,
)
from ...models import ModelCostProfile
from .dependency_lock import verify_dependency_lock


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def _raw_provider_record(record: Any) -> dict[str, Any] | None:
    if record is None:
        return None
    return _jsonable(record)


def frozen_executor_costing(record: EvaluationLifecycle, model_identity: Any) -> tuple[str, LocalComputeCostAssumptions | None, ModelCostProfile | None]:
    """Resolve only the exact cost assumptions bound into a run's frozen config."""
    economics = (record.frozen_configuration or {}).get("economics", {})
    if not isinstance(economics, Mapping):
        raise LifecycleError("frozen economic assumptions are malformed")
    basis = economics.get("inference_cost_basis", INFERENCE_COST_BASIS_UNKNOWN)
    currency = economics.get("currency", "USD")
    if not isinstance(currency, str) or not currency.strip():
        raise LifecycleError("frozen economic currency is missing")
    if basis == INFERENCE_COST_BASIS_UNKNOWN:
        return basis, None, None
    if basis == INFERENCE_COST_BASIS_LOCAL_COMPUTE:
        local = economics.get("local_compute_assumptions")
        if local is None:
            # Read the established legacy field without changing its meaning.
            local = {"currency": currency, "cost_per_second": economics.get("compute_cost_per_second")}
        if not isinstance(local, Mapping) or local.get("cost_per_second") is None:
            raise LifecycleError("frozen local-compute basis has no configured per-second rate")
        try:
            rate = Decimal(str(local["cost_per_second"]))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise LifecycleError("frozen local-compute rate is invalid") from exc
        if not rate.is_finite() or rate < 0 or local.get("currency", currency) != currency:
            raise LifecycleError("frozen local-compute currency or rate is invalid")
        return basis, LocalComputeCostAssumptions(currency, rate, str(local.get("notes", ""))), None
    if basis == INFERENCE_COST_BASIS_TOKEN_PRICING:
        profiles = economics.get("model_cost_profiles", ())
        if not isinstance(profiles, (list, tuple)):
            raise LifecycleError("frozen model-cost profiles are malformed")
        matches = [item for item in profiles if isinstance(item, Mapping) and
                   (item.get("provider"), item.get("identifier"), item.get("digest")) ==
                   (getattr(model_identity, "provider", None), getattr(model_identity, "model_name", None), getattr(model_identity, "digest", None))]
        if len(matches) != 1:
            raise LifecycleError("frozen token-pricing basis requires one exact profile for this model identity")
        item = matches[0]
        if item.get("currency") != currency or item.get("input_rate_per_million_tokens") is None or item.get("output_rate_per_million_tokens") is None:
            raise LifecycleError("frozen token-pricing profile must provide both rates in the frozen currency")
        if not isinstance(item.get("is_illustrative", False), bool):
            raise LifecycleError("frozen token-pricing illustrative flag must be boolean")
        try:
            profile = ModelCostProfile(
                model_identity=model_identity, currency=currency,
                input_rate_per_million_tokens=Decimal(str(item["input_rate_per_million_tokens"])),
                output_rate_per_million_tokens=Decimal(str(item["output_rate_per_million_tokens"])),
                rate_source=str(item.get("rate_source", "user-defined")),
                is_illustrative=bool(item.get("is_illustrative", False)),
                effective_date=str(item.get("effective_date", "")),
                profile_version=str(item.get("profile_version", "1.0")),
                notes=str(item.get("notes", "")),
            )
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise LifecycleError("frozen token-pricing profile is invalid") from exc
        return basis, None, profile
    raise LifecycleError("frozen inference-cost basis is unsupported")


@dataclass(frozen=True)
class ControlledCaseView:
    run_id: str
    run_kind: str
    stage: str
    case_id: str
    workflow_id: str
    block_id: str
    presentation_position: int
    invoice: InvoiceInput
    status: str
    attempts: tuple[Mapping[str, Any], ...]
    provisional_output: WorkflowOutput | None = None


class ControlledWorkflowRunner:
    """Route one assigned invoice through the established workflow boundary."""

    def __init__(self, coordinator: EvaluationCoordinator) -> None:
        self.coordinator = coordinator

    def assigned_case(self, run_id: str) -> ControlledCaseView:
        record = self.coordinator.store.load(run_id)
        if record.stage != LifecycleStage.EXECUTING.value:
            raise LifecycleError("controlled cases are available only during execution")
        assignment = record.active_case or record._next_assignment()
        if assignment is None:
            raise LifecycleError("all assigned cases are terminal")
        material = self.coordinator.store.reviewer_material(record)
        if material.get("case_id") != assignment.get("case_id"):
            raise LifecycleError("reviewer material does not match the persisted assignment")
        invoice = contract_from_dict("invoice_input", material["invoice"])
        if invoice.case_id != assignment["case_id"]:
            raise LifecycleError("reviewer invoice identity does not match its assigned case")
        candidate = record.active_case.get("agent_candidate") if record.active_case else None
        provisional = contract_from_dict("workflow_output", candidate["workflow_output"]) if candidate else None
        return ControlledCaseView(
            run_id, record.run_kind, record.stage, assignment["case_id"], assignment["workflow_id"],
            assignment["block_id"], assignment["presentation_position"], invoice,
            str(assignment.get("status", "not_started")),
            tuple(record.active_case.get("execution_attempts", ())) if record.active_case else (), provisional,
        )

    def begin_or_resume(self, run_id: str, *, actor: str, current_configuration_sha256: str) -> ControlledCaseView:
        record = self.coordinator.store.load(run_id)
        self._assert_frozen_implementation(record)
        if record.active_case:
            if record.active_case.get("status") in {"paused", "interrupted"}:
                self.coordinator.transition(
                    run_id, "resume_active_case", actor=actor,
                    current_configuration_sha256=current_configuration_sha256,
                )
        else:
            assignment = record._next_assignment()
            if assignment is None:
                raise LifecycleError("all assigned cases are terminal")
            self.coordinator.transition(
                run_id, "begin_assigned_case", case_id=assignment["case_id"],
                workflow_id=assignment["workflow_id"], block_id=assignment["block_id"],
                actor=actor, current_configuration_sha256=current_configuration_sha256,
            )
        return self.assigned_case(run_id)

    def submit_manual(
        self, run_id: str, output: WorkflowOutput, *, actor: str,
        current_configuration_sha256: str, active_human_effort_ms: Decimal,
        review_elapsed_ms: Decimal | None, active_effort_completeness: str = "complete",
    ) -> WorkflowRun:
        view = self.begin_or_resume(run_id, actor=actor, current_configuration_sha256=current_configuration_sha256)
        if view.workflow_id != "manual":
            raise LifecycleError("the next assigned case belongs to the agent-assisted workflow")
        if output.case_id != view.case_id or output.workflow_id != "manual":
            raise LifecycleError("manual output identity differs from the assigned invoice")
        validation, evaluation = validate_workflow_output(view.invoice, output)
        if output.decision == Decision.ACCEPT and validation.deterministic_unsafe_to_accept:
            raise LifecycleError("deterministic controls block acceptance of this invoice")
        run = ManualWorkflow().process(
            view.invoice, output=output, timestamp_utc=_now(), human_effort_ms=active_human_effort_ms,
            processing_duration_ms=review_elapsed_ms,
        )
        grounding = ground_workflow_output(view.invoice, output)
        self._terminalize(
            run_id, view, run, actor=actor, current_configuration_sha256=current_configuration_sha256,
            human_effort_ms=active_human_effort_ms, elapsed_ms=review_elapsed_ms,
            active_effort_completeness=active_effort_completeness,
            validation=validation, grounding=grounding, evaluation=evaluation,
        )
        return run

    def run_agent_attempt(
        self, run_id: str, executor: Any, *, actor: str, current_configuration_sha256: str,
        recovery_reason: str | None = None,
    ) -> ControlledCaseView:
        view = self.begin_or_resume(run_id, actor=actor, current_configuration_sha256=current_configuration_sha256)
        if view.workflow_id != "agent-assisted":
            raise LifecycleError("the next assigned case belongs to the manual workflow")
        record = self.coordinator.store.load(run_id)
        if current_configuration_sha256 != record.frozen_configuration_sha256:
            raise LifecycleError("configuration drift blocks model execution")
        if record.active_case and any(item.get("status") == "in_progress" for item in record.active_case.get("execution_attempts", ())):
            raise LifecycleError("a prior model call has an interrupted, unknown outcome; close it as a technical failure")
        self._assert_executor_matches_frozen(record, executor)
        attempts = list(record.active_case.get("execution_attempts", ()))
        if record.active_case.get("agent_candidate"):
            raise LifecycleError("a valid candidate is awaiting human review; another model attempt is not authorized")
        if attempts and (not recovery_reason or not recovery_reason.strip()):
            raise LifecycleError("replacement execution requires an explicit reviewer recovery reason")
        if attempts:
            retry = record.frozen_configuration.get("retry_policy", {})
            allowed_reasons = retry.get("recovery_reasons") if isinstance(retry, Mapping) else None
            if allowed_reasons and recovery_reason not in allowed_reasons:
                raise LifecycleError("recovery reason is not allowed by the frozen retry policy")
        model_identity = getattr(executor, "model_identity", None)
        attempt_id = "attempt-" + uuid.uuid4().hex
        attempt_sequence = len(attempts) + 1
        self.coordinator.transition(
            run_id, "record_active_execution_attempt", actor=actor,
            attempt={
                "attempt_id": attempt_id, "attempt_sequence": attempt_sequence,
                "status": "in_progress", "model_name": getattr(executor, "model_name", None),
                "model_digest": getattr(model_identity, "digest", None),
                "recovery_reason": recovery_reason, "started_at_utc": _now(),
                "telemetry_completeness": "pending",
            },
        )
        run = AgentAssistedWorkflow(
            executor, policy=RetryPolicy(max_agent_attempts=1, max_retries=0,
                                         timeout_seconds=int(executor.timeout_seconds)),
        ).process(view.invoice, timestamp_utc=_now(), human_effort_ms=Decimal("0"))
        raw_records = tuple(_raw_provider_record(item) for item in run.execution_records)
        if len(raw_records) > 1:
            raise LifecycleError("one explicit attempt may produce only one provider execution record")
        raw = raw_records[0] if raw_records else None
        status = "completed" if run.output.processing_status == "completed" else self._failure_status(run.output.failure_type)
        event = next((item for item in reversed(run.events) if item.event_type in {"model_execution_completed", "model_execution_failed"}), None)
        attempt = {
                "attempt_id": attempt_id,
                "attempt_sequence": attempt_sequence, "status": status,
                "model_name": getattr(executor, "model_name", None),
                "model_digest": getattr(model_identity, "digest", None),
                "recovery_reason": recovery_reason,
                "failure_reason": run.output.failure_type if status != "completed" else None,
                "raw_response": raw.get("response_text") if raw else None,
                "provider_record": raw,
                "runtime_configuration": raw.get("runtime_configuration") if raw else None,
                "input_tokens": raw.get("input_tokens") if raw else None,
                "output_tokens": raw.get("output_tokens") if raw else None,
                "provider_duration_ms": raw.get("total_duration_ms") if raw else None,
                "client_elapsed_ms": raw.get("client_elapsed_ms") if raw else None,
                "inference_cost": (str(event.inference_cost) if event and event.inference_cost is not None else None),
                "events": [contract_to_dict(item) for item in run.events if item.event_type in {"model_execution_started", "model_execution_completed", "model_execution_failed"}],
                "telemetry_completeness": "observed" if raw else "unavailable",
            }
        self.coordinator.transition(
            run_id, "finish_active_execution_attempt", attempt_id=attempt_id,
            evidence=attempt, actor=actor,
        )
        if run.output.processing_status == "failed":
            return self.assigned_case(run_id)
        candidate = {
            "workflow_output": contract_to_dict(run.output),
            "events": [contract_to_dict(item) for item in run.events],
            "provider_records": [raw] if raw else [],
            "initial_validation": _jsonable(run.initial_validation),
            "initial_grounding": _jsonable(run.initial_grounding),
            "recovery_reason": recovery_reason,
        }
        self.coordinator.transition(run_id, "store_agent_candidate", candidate=candidate, actor=actor)
        return self.assigned_case(run_id)

    def submit_agent_review(
        self, run_id: str, reviewed_output: WorkflowOutput, *, actor: str,
        current_configuration_sha256: str, active_human_effort_ms: Decimal,
        review_elapsed_ms: Decimal | None, active_effort_completeness: str = "complete",
    ) -> WorkflowRun:
        view = self.assigned_case(run_id)
        if view.workflow_id != "agent-assisted" or view.provisional_output is None:
            raise LifecycleError("a valid agent candidate is required before human review")
        record = self.coordinator.store.load(run_id)
        candidate = record.active_case["agent_candidate"]
        initial_events = tuple(contract_from_dict("event_log", item) for item in candidate.get("events", ()))
        initial_run = WorkflowRun(
            view.case_id, "agent-assisted", view.provisional_output, initial_events,
            tuple(candidate.get("provider_records", ())), initial_output=view.provisional_output,
        )
        reviewed = AgentAssistedWorkflow(
            _NeverExecute(), policy=RetryPolicy(max_agent_attempts=1, max_retries=0),
        ).review_existing(
            view.invoice, initial_run, reviewed_output, timestamp_utc=_now(),
            human_effort_ms=active_human_effort_ms, processing_duration_ms=review_elapsed_ms,
        )
        validation, evaluation = validate_workflow_output(view.invoice, reviewed.output)
        if reviewed.output.decision == Decision.ACCEPT and validation.deterministic_unsafe_to_accept:
            raise LifecycleError("deterministic controls block acceptance of the reviewed invoice")
        grounding = ground_workflow_output(view.invoice, reviewed.output)
        self._terminalize(
            run_id, view, reviewed, actor=actor, current_configuration_sha256=current_configuration_sha256,
            human_effort_ms=active_human_effort_ms, elapsed_ms=review_elapsed_ms,
            active_effort_completeness=active_effort_completeness,
            validation=validation, grounding=grounding, evaluation=evaluation,
            initial_validation=candidate.get("initial_validation"),
            initial_grounding=candidate.get("initial_grounding"),
        )
        return reviewed

    def close_technical_failure(self, run_id: str, *, actor: str, current_configuration_sha256: str, active_human_effort_ms: Decimal, elapsed_ms: Decimal | None, reason: str, active_effort_completeness: str = "complete") -> None:
        view = self.assigned_case(run_id)
        record = self.coordinator.store.load(run_id)
        if view.workflow_id != "agent-assisted" or not record.active_case.get("execution_attempts"):
            raise LifecycleError("technical failure closure requires a preserved failed agent attempt")
        if any(item.get("status") == "in_progress" for item in record.active_case.get("execution_attempts", ())):
            self.coordinator.transition(run_id, "close_interrupted_attempts", actor=actor, reason=reason)
            record = self.coordinator.store.load(run_id)
        if record.active_case.get("status") in {"paused", "interrupted"}:
            record, _ = self.coordinator.transition(
                run_id, "resume_active_case", actor=actor,
                current_configuration_sha256=current_configuration_sha256,
            )
        evidence = {
            "terminal_failure_reason": reason,
            "review_interval": self._review_interval(view.case_id, active_human_effort_ms, elapsed_ms, active_effort_completeness),
        }
        self.coordinator.transition(
            run_id, "record_terminal_case", case_id=view.case_id, workflow_id=view.workflow_id,
            block_id=view.block_id, terminal_status="technical_failure", decision=None,
            evidence=evidence, actor=actor, current_configuration_sha256=current_configuration_sha256,
        )

    def _terminalize(
        self, run_id: str, view: ControlledCaseView, run: WorkflowRun, *, actor: str,
        current_configuration_sha256: str, human_effort_ms: Decimal, elapsed_ms: Decimal | None,
        active_effort_completeness: str = "complete",
        validation: Any, grounding: Any, evaluation: Any, initial_validation: Any = None,
        initial_grounding: Any = None,
    ) -> None:
        if run.output.processing_status != "completed":
            raise LifecycleError("failed outputs must use technical-failure closure")
        record = self.coordinator.store.load(run_id)
        case = record.active_case or {}
        if run.workflow_id == "agent-assisted" and not case.get("agent_candidate"):
            raise LifecycleError("agent disposition cannot be submitted without a preserved valid model candidate")
        evidence = {
            "workflow_output": contract_to_dict(run.output),
            "output": contract_to_dict(run.output),
            "initial_workflow_output": contract_to_dict(run.initial_output) if run.initial_output else contract_to_dict(run.output),
            "events": [contract_to_dict(item) for item in run.events],
            "execution_records": [dict(item) if isinstance(item, Mapping) else _raw_provider_record(item) for item in run.execution_records],
            "initial_validation": _jsonable(initial_validation if initial_validation is not None else run.initial_validation),
            "final_validation": _jsonable(validation),
            "initial_grounding": _jsonable(initial_grounding if initial_grounding is not None else run.initial_grounding),
            "final_grounding": _jsonable(grounding),
            "behavioral_assessment": (
                assessment_to_dict(assess_initial_behavior(
                    view.invoice, run.initial_output, run.initial_grounding, run.initial_validation,
                    attempt_id=(case.get("execution_attempts") or [{}])[-1].get("attempt_id"),
                    model_identity=(case.get("execution_attempts") or [{}])[-1].get("model_name"),
                )) if run.workflow_id == "agent-assisted" and run.initial_output else None
            ),
            "financial_exposure": contract_to_dict(calculate_financial_exposure(
                view.invoice, evaluation, unsafe_approval=run.output.decision == Decision.ACCEPT and validation.deterministic_unsafe_to_accept,
            )) if evaluation is not None else None,
            "review_interval": self._review_interval(view.case_id, human_effort_ms, elapsed_ms, active_effort_completeness),
        }
        self.coordinator.transition(
            run_id, "record_terminal_case", case_id=view.case_id, workflow_id=view.workflow_id,
            block_id=view.block_id, terminal_status="completed", decision=run.output.decision.value,
            evidence=evidence, actor=actor, current_configuration_sha256=current_configuration_sha256,
        )

    @staticmethod
    def _review_interval(case_id: str, active_ms: Decimal, elapsed_ms: Decimal | None, effort_completeness: str = "complete") -> dict[str, Any]:
        if active_ms < 0 or (elapsed_ms is not None and elapsed_ms < 0):
            raise LifecycleError("review measurements cannot be negative")
        if effort_completeness not in {"complete", "partial", "unavailable"}:
            raise LifecycleError("active-effort completeness must be complete, partial, or unavailable")
        return {
            "interval_id": "evaluation-review-" + case_id,
            "case_id": case_id,
            "active_duration_ms": str(active_ms),
            "elapsed_duration_ms": str(elapsed_ms) if elapsed_ms is not None else None,
            "effort_completeness": effort_completeness,
            "elapsed_completeness": "complete" if elapsed_ms is not None else "unavailable",
        }

    @staticmethod
    def _failure_status(failure_type: str | None) -> str:
        if failure_type == "timeout":
            return "timeout"
        if failure_type in {"invalid_json", "invalid_output", "contract_validation"}:
            return "invalid_output"
        return "provider_error"

    @staticmethod
    def _assert_executor_matches_frozen(record: EvaluationLifecycle, executor: Any) -> None:
        config = record.frozen_configuration or {}
        if not record.frozen_configuration_sha256:
            raise LifecycleError("no frozen configuration is present")
        requested = config.get("requested_inference_settings", {})
        model = config.get("model", {})
        identity = getattr(executor, "model_identity", None)
        model_name = getattr(executor, "model_name", None)
        digest = getattr(identity, "digest", None)
        allowed = [(model.get("identifier"), model.get("digest"))]
        allowed.extend((item.get("identifier"), item.get("digest")) for item in model.get("approved_replacements", ()) if isinstance(item, Mapping))
        if (model_name, digest) not in allowed:
            raise LifecycleError("selected model identity or digest differs from the frozen primary/replacement set")
        if getattr(executor, "timeout_seconds", None) != requested.get("timeout_seconds"):
            raise LifecycleError("executor timeout differs from the frozen requested timeout")
        if getattr(executor, "context_window", None) != requested.get("context_window") or getattr(executor, "seed", None) != requested.get("seed"):
            raise LifecycleError("executor context-window or seed differs from frozen requested settings")
        basis, compute_assumptions, token_profile = frozen_executor_costing(record, identity)
        if getattr(executor, "inference_cost_basis", INFERENCE_COST_BASIS_UNKNOWN) != basis:
            raise LifecycleError("executor inference-cost basis differs from frozen economics")
        if getattr(executor, "cost_assumptions", None) != compute_assumptions:
            raise LifecycleError("executor local-compute assumptions differ from frozen economics")
        if getattr(executor, "cost_profile", None) != token_profile:
            raise LifecycleError("executor model-pricing profile differs from frozen economics")
        if requested.get("temperature") != 0 or requested.get("num_predict") != 1600:
            raise LifecycleError("current Ollama adapter does not implement the frozen temperature or generation budget")
        prompt = getattr(executor, "system_prompt", None)
        expected_prompt = config.get("prompt", {}).get("sha256")
        observed_prompt = hashlib.sha256(prompt.encode("utf-8")).hexdigest() if isinstance(prompt, str) else None
        if observed_prompt != expected_prompt:
            raise LifecycleError("executor prompt fingerprint differs from frozen configuration")
        if record.run_kind == "formal_evaluation":
            provider = getattr(executor, "provider", None)
            version_reader = getattr(provider, "runtime_version", None)
            try:
                observed_runtime = version_reader() if version_reader else None
            except Exception:
                observed_runtime = None
            if observed_runtime != config.get("runtime", {}).get("version"):
                raise LifecycleError("runtime version is unavailable or differs from frozen configuration")

    @staticmethod
    def _assert_frozen_implementation(record: EvaluationLifecycle) -> None:
        """Fail closed if a formal run's committed code revision has drifted."""
        if record.run_kind != "formal_evaluation":
            return
        config = record.frozen_configuration or {}
        root = Path(__file__).resolve().parents[4]
        revision = application_revision_metadata(str(root))
        repository = config.get("repository", {})
        if revision.get("commit") != repository.get("commit") or revision.get("working_tree_status") != "clean":
            raise LifecycleError("repository revision or working tree differs from the frozen implementation")
        expected = config.get("implementation_sources")
        if not isinstance(expected, Mapping) or not expected:
            raise LifecycleError("frozen implementation source digests are missing")
        source_paths = {
            "app": root / "app.py",
            "workflows": root / "src/synthetic_work_economics/experiments/invoice_processing/workflows.py",
            "rules": root / "src/synthetic_work_economics/experiments/invoice_processing/rules.py",
            "grounding": root / "src/synthetic_work_economics/experiments/invoice_processing/grounding.py",
            "verification": root / "src/synthetic_work_economics/experiments/invoice_processing/verification.py",
            "behavioral": root / "src/synthetic_work_economics/experiments/invoice_processing/behavioral.py",
            "scoring": root / "src/synthetic_work_economics/experiments/invoice_processing/scoring.py",
            "matching": root / "src/synthetic_work_economics/experiments/invoice_processing/matching.py",
            "generation": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_generation.py",
            "allocation": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_generation.py",
            "lifecycle": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_lifecycle.py",
            "runtime": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_runtime.py",
            "configuration": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_configuration.py",
            "dependency_lock": root / "requirements-lock.txt",
            "economics": root / "src/synthetic_work_economics/experiments/invoice_processing/economics.py",
        }
        for name, path in source_paths.items():
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected.get(name):
                raise LifecycleError(f"frozen implementation digest differs for {name}")
        dependency_status = verify_dependency_lock(root / "requirements-lock.txt")
        if not dependency_status["verified"] or dependency_status["lock_sha256"] != config.get("dependencies", {}).get("lock_sha256"):
            raise LifecycleError("installed dependencies differ from the frozen dependency lock")


class _NeverExecute:
    def execute(self, *_args, **_kwargs):
        raise LifecycleError("review_existing must not execute a second model request")
