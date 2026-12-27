"""Fail-closed local lifecycle and protected storage for a future evaluation.

The module defines transitions but does not prepare a real run on import. The
default store contains no artifacts until a researcher explicitly creates a
preparation record. Local permissions and hashes are integrity/access controls,
not independent evaluator custody.
"""

from __future__ import annotations

import json
import os
import re
import copy
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, Mapping

from .contracts import Decision, ReferenceAnswer, WorkflowOutput, contract_from_dict, contract_to_dict
from .integrity import canonical_json_bytes, sha256_commitment, verify_commitment
from .scoring import score_workflow_output
from .workbench import _exclusive_session_lock

LIFECYCLE_VERSION = "controlled-evaluation-lifecycle-1"
RESEARCH_DECISIONS = (
    "population_and_design",
    "reference_completeness_and_scoring",
    "matching_and_exception_complexity",
    "behavioral_materiality",
    "formal_model_and_digest",
    "request_and_runtime_configuration",
    "retry_recovery_and_stopping",
    "terminal_failure_handling",
    "human_effort_timing_boundaries",
    "economic_cost_assumptions",
    "exposure_and_reporting_thresholds",
    "evidence_and_custody_procedure",
    "interruption_and_protocol_deviation_rules",
)
RESEARCH_DECISION_GUIDANCE = {
    "population_and_design": {"proposal": "24 cases; 12 matched pairs; ABBA blocks. Three top-level categories and four operational case types as clarified in Handoff 3A-R2.", "consequence": "Defines population composition, block balance, and category aggregation.", "reference": "docs/experiment-protocol.md §2; approved clarification: Handoff 3A-R2 §3"},
    "reference_completeness_and_scoring": {"proposal": "Use complete, independently authored source-field references and the existing material-field scorer.", "consequence": "Determines reference coverage and four-outcome scoring validity.", "reference": "docs/experiment-protocol.md §§5, 8"},
    "matching_and_exception_complexity": {"proposal": "Use the exact deterministic bands and tiers in the frozen matching specification.", "consequence": "Determines which cross-workflow cases form matched pairs.", "reference": "docs/experiment-protocol.md §2.3; matching.py"},
    "behavioral_materiality": {"proposal": "Preserve the current provisional behavioral criteria until explicitly reviewed.", "consequence": "Determines which first-pass deviations receive materiality flags.", "reference": "behavioral.py; docs/experiment-protocol.md §§5, 8"},
    "formal_model_and_digest": {"proposal": "Require an observed model identifier and digest plus a separately reviewed replacement policy.", "consequence": "Binds inference evidence and recovery eligibility to model identity.", "reference": "docs/experiment-protocol.md §§4, 6"},
    "request_and_runtime_configuration": {"proposal": "Record requested settings separately from runtime-confirmed settings; unknown observations stay unavailable.", "consequence": "Bounds reproducibility claims and blocks configuration drift.", "reference": "docs/experiment-protocol.md §6"},
    "retry_recovery_and_stopping": {"proposal": "Use the explicit finite attempt/recovery allowance in the candidate configuration.", "consequence": "Sets when replacement inference is allowed and when a case closes technically.", "reference": "docs/experiment-protocol.md §§4, 6"},
    "terminal_failure_handling": {"proposal": "Preserve technical failures and known expenditure without correctness credit.", "consequence": "Affects attempted counts and cost numerators, not business outcomes.", "reference": "docs/experiment-protocol.md §§7, 8"},
    "human_effort_timing_boundaries": {"proposal": "Use separately recorded active effort, review elapsed time, provider time, and client latency.", "consequence": "Defines time measurement completeness and labor allocation.", "reference": "docs/experiment-protocol.md §§4, 7"},
    "economic_cost_assumptions": {"proposal": "Use the existing Synthetic Work Economics formulas and disclose unknown quantities.", "consequence": "Determines workflow cost and cost per correctly dispositioned outcome.", "reference": "docs/experiment-protocol.md §§7, 9"},
    "exposure_and_reporting_thresholds": {"proposal": "Keep potential exposure separate from workflow cost and realized loss; apply the approved maximum-variance basis.", "consequence": "Determines exposure reporting without treating invoice face value as automatic loss.", "reference": "docs/experiment-protocol.md §§3, 7; prior researcher approval recorded in Handoff 2U"},
    "evidence_and_custody_procedure": {"proposal": "Local SHA-256 and restrictive permissions are integrity aids, not independent custody.", "consequence": "Determines where and how seed/reference commitments are held and disclosed.", "reference": "docs/experiment-protocol.md §§6, 10"},
    "interruption_and_protocol_deviation_rules": {"proposal": "Preserve interrupted evidence and record deviations; do not silently repair or rerun locked cases.", "consequence": "Determines restart eligibility and whether analysis is withheld.", "reference": "docs/experiment-protocol.md §§6, 10"},
}
BLOCK_SEQUENCE = ("block-1", "block-2", "block-3", "block-4")
WORKFLOW_BY_BLOCK = {"block-1": "manual", "block-2": "agent-assisted", "block-3": "agent-assisted", "block-4": "manual"}
TERMINAL_STATES = {"completed", "technical_failure"}


class LifecycleError(ValueError):
    """A requested transition violates an approval, integrity, or order gate."""


class LifecycleStage(str, Enum):
    PREPARATION = "preparation"
    READY = "readiness_approved"
    FROZEN = "frozen"
    SEALED = "generated_and_sealed"
    COMMITTED = "pre_execution_commitment_registered"
    EXECUTING = "controlled_execution"
    LOCKED = "all_cases_terminal_and_locked"
    RELEASED = "references_released"
    VERIFIED = "commitment_verified"
    SCORED = "scored_and_exported"


@dataclass
class EvaluationLifecycle:
    run_id: str
    protocol_version: str
    run_kind: str = "formal_evaluation"
    stage: str = LifecycleStage.PREPARATION.value
    created_at_utc: str = ""
    updated_at_utc: str = ""
    approvals: dict[str, dict[str, Any]] = field(default_factory=dict)
    frozen_configuration: dict[str, Any] | None = None
    frozen_configuration_sha256: str | None = None
    dataset_id: str | None = None
    commitment_metadata: dict[str, Any] | None = None
    commitment_registration: dict[str, Any] | None = None
    execution_started: dict[str, Any] | None = None
    active_case: dict[str, Any] | None = None
    assignments: tuple[dict[str, Any], ...] = ()
    protected_artifacts: dict[str, Any] | None = None
    terminal_cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    release_authorization: dict[str, Any] | None = None
    verification_record: dict[str, Any] | None = None
    scored_export: dict[str, Any] | None = None
    scored_export_payload: dict[str, Any] | None = None
    audit_events: list[dict[str, Any]] = field(default_factory=list)
    storage_revision: int = 0

    def __post_init__(self) -> None:
        if not re.fullmatch(r"run-[a-f0-9]{24}", self.run_id):
            raise LifecycleError("invalid lifecycle run identifier")
        if self.stage not in {stage.value for stage in LifecycleStage}:
            raise LifecycleError("unknown evaluation lifecycle stage")
        if self.run_kind not in {"formal_evaluation", "development_fixture"}:
            raise LifecycleError("unknown evaluation lifecycle run kind")
        if not self.protocol_version:
            raise LifecycleError("protocol version is required")
        if type(self.storage_revision) is not int or self.storage_revision < 0:
            raise LifecycleError("storage revision must be a non-negative integer")

    @classmethod
    def new(cls, protocol_version: str, *, development_fixture: bool = False) -> "EvaluationLifecycle":
        now = _utc_now()
        return cls(
            "run-" + uuid.uuid4().hex[:24], protocol_version,
            run_kind="development_fixture" if development_fixture else "formal_evaluation",
            created_at_utc=now, updated_at_utc=now,
        )

    def readiness_issues(self) -> tuple[str, ...]:
        issues = []
        for decision in RESEARCH_DECISIONS:
            approval = self.approvals.get(decision)
            if approval is None:
                issues.append(f"approval missing: {decision}")
            elif not approval.get("approved"):
                issues.append(f"not approved: {decision}")
        return tuple(issues)

    def approve_decision(self, decision: str, *, actor: str, approved: bool, rationale: str, evidence_locator: str, approved_value: Any = None) -> None:
        if self.stage not in {LifecycleStage.PREPARATION.value, LifecycleStage.READY.value}:
            raise LifecycleError("research decisions are immutable after freeze")
        if decision not in RESEARCH_DECISIONS:
            raise LifecycleError("unknown researcher decision")
        if type(approved) is not bool:
            raise LifecycleError("researcher approval must be explicitly true or false")
        _require_actor(actor, rationale, evidence_locator)
        prior_stage = self.stage
        prior = self.approvals.get(decision)
        record = {
            "actor": actor.strip(), "approved": approved, "rationale": rationale.strip(),
            "evidence_locator": evidence_locator.strip(), "recorded_at_utc": _utc_now(),
            "approved_value": _json_value(approved_value) if approved_value is not None else None,
        }
        if prior is not None:
            record["supersedes_sha256"] = sha256_commitment(prior)
        self.approvals[decision] = record
        self.stage = LifecycleStage.READY.value if not self.readiness_issues() else LifecycleStage.PREPARATION.value
        self._record_event("approve_research_decision" if approved else "record_no_go", actor, record, from_stage=prior_stage)

    def freeze(self, configuration: Mapping[str, Any], *, actor: str, explicit_confirmation: str) -> str:
        if self.stage != LifecycleStage.READY.value or self.readiness_issues():
            raise LifecycleError("freeze is blocked until every researcher decision is explicitly approved")
        if explicit_confirmation != f"FREEZE {self.run_id}":
            raise LifecycleError("freeze confirmation phrase does not match this run")
        _require_actor(actor, "freeze confirmation", explicit_confirmation)
        _validate_freeze_configuration(configuration)
        frozen = json.loads(canonical_json_bytes(dict(configuration)))
        digest = sha256_commitment(frozen)
        prior_stage = self.stage
        self.frozen_configuration = frozen
        self.frozen_configuration_sha256 = digest
        self.stage = LifecycleStage.FROZEN.value
        self._record_event("freeze_configuration", actor, {"configuration_sha256": digest}, from_stage=prior_stage)
        return digest

    def seal_population(self, population, store: "EvaluationStore", *, actor: str) -> None:
        if self.stage != LifecycleStage.FROZEN.value:
            raise LifecycleError("generation is blocked until an approved configuration is frozen")
        if population.artifact_class != self.run_kind:
            raise LifecycleError("development fixtures cannot be promoted into a formal evaluation run")
        if population.commitment.frozen_configuration_sha256 != self.frozen_configuration_sha256:
            raise LifecycleError("population configuration fingerprint differs from the frozen configuration")
        if self.dataset_id is not None:
            raise LifecycleError("a population has already been sealed for this run")
        _require_actor(actor, "seal one generated population", self.run_id)
        prior_stage = self.stage
        self.protected_artifacts = {
            "protected": population.protected_bundle(),
            "reviewer": population._reviewer_artifact(),
        }
        self.dataset_id = population.dataset_id
        self.assignments = tuple({
            "case_id": item.case_id, "workflow_id": item.workflow_id,
            "block_id": item.block_id, "presentation_position": item.presentation_position,
        } for item in population.assignments)
        self.commitment_metadata = asdict(population.commitment)
        self.stage = LifecycleStage.SEALED.value
        self._record_event("seal_population", actor, {"dataset_id": self.dataset_id, "reference_sha256": population.commitment.reference_sha256}, from_stage=prior_stage)

    def register_commitment(self, *, published_sha256: str, publication_locator: str, actor: str) -> None:
        if self.stage != LifecycleStage.SEALED.value or self.commitment_metadata is None:
            raise LifecycleError("commitment registration requires one sealed population")
        if published_sha256 != self.commitment_metadata.get("reference_sha256"):
            raise LifecycleError("published digest does not match the sealed reference artifact")
        _require_actor(actor, "register pre-execution commitment", publication_locator)
        prior_stage = self.stage
        self.commitment_registration = {
            "sha256": published_sha256, "publication_locator": publication_locator.strip(),
            "actor": actor.strip(), "registered_at_utc": _utc_now(),
        }
        self.stage = LifecycleStage.COMMITTED.value
        self._record_event("register_pre_execution_commitment", actor, self.commitment_registration, from_stage=prior_stage)

    def start_execution(self, *, actor: str, explicit_confirmation: str, current_configuration_sha256: str) -> None:
        if self.stage != LifecycleStage.COMMITTED.value:
            raise LifecycleError("execution requires a registered pre-execution commitment")
        if current_configuration_sha256 != self.frozen_configuration_sha256:
            raise LifecycleError("configuration drift blocks controlled execution")
        expected = f"START EVALUATION {self.run_id} {str(self.frozen_configuration_sha256)[:12]}"
        if explicit_confirmation != expected:
            raise LifecycleError("execution confirmation phrase does not match the frozen run")
        _require_actor(actor, "start controlled execution", explicit_confirmation)
        prior_stage = self.stage
        self.execution_started = {"actor": actor.strip(), "started_at_utc": _utc_now(), "configuration_sha256": current_configuration_sha256}
        self.stage = LifecycleStage.EXECUTING.value
        self._record_event("start_execution", actor, self.execution_started, from_stage=prior_stage)

    def begin_assigned_case(self, *, case_id: str, workflow_id: str, block_id: str, actor: str, current_configuration_sha256: str) -> dict[str, Any]:
        if self.stage != LifecycleStage.EXECUTING.value:
            raise LifecycleError("case review requires an active controlled execution")
        if current_configuration_sha256 != self.frozen_configuration_sha256:
            raise LifecycleError("configuration drift blocks the next assigned case")
        if self.active_case is not None:
            raise LifecycleError("resume or terminally close the current assigned case before advancing")
        expected = self._next_assignment()
        if expected is None or (case_id, workflow_id, block_id) != (expected["case_id"], expected["workflow_id"], expected["block_id"]):
            raise LifecycleError("requested case is not the next frozen assignment")
        _require_actor(actor, "begin assigned case", case_id)
        self.active_case = {**expected, "status": "active", "started_at_utc": _utc_now(), "checkpoints": [], "review_measurement": {"active_human_effort_ms": "0", "review_elapsed_ms": None, "elapsed_completeness": "unavailable", "timer_status": "not_started"}}
        self._record_event("begin_assigned_case", actor, {"case_id": case_id, "workflow_id": workflow_id, "block_id": block_id})
        return dict(self.active_case)

    def checkpoint_active_case(self, *, status: str, actor: str, note: str = "", review_measurement: Mapping[str, Any] | None = None) -> None:
        if self.stage != LifecycleStage.EXECUTING.value or self.active_case is None:
            raise LifecycleError("there is no active assigned case to checkpoint")
        if status not in {"paused", "interrupted", "active"}:
            raise LifecycleError("unsupported active-case checkpoint state")
        _require_actor(actor, note or status, self.active_case["case_id"])
        checkpoint = {"status": status, "timestamp_utc": _utc_now(), "note": note.strip()}
        if review_measurement is not None:
            measurement = _json_value(dict(review_measurement))
            if Decimal(str(measurement.get("active_human_effort_ms", "-1"))) < 0:
                raise LifecycleError("review effort checkpoint cannot be negative")
            if measurement.get("review_elapsed_ms") is not None and Decimal(str(measurement["review_elapsed_ms"])) < 0:
                raise LifecycleError("review elapsed checkpoint cannot be negative")
            if measurement.get("active_effort_completeness", "complete") not in {"complete", "partial", "unavailable"}:
                raise LifecycleError("review effort completeness must be complete, partial, or unavailable")
            if measurement.get("elapsed_completeness", "unavailable") not in {"complete", "partial", "unavailable"}:
                raise LifecycleError("review elapsed completeness must be complete, partial, or unavailable")
            self.active_case["review_measurement"] = measurement
            checkpoint["review_measurement"] = measurement
        self.active_case["checkpoints"].append(checkpoint)
        self.active_case["status"] = status
        self._record_event("checkpoint_assigned_case", actor, {"case_id": self.active_case["case_id"], **checkpoint})

    def record_active_execution_attempt(self, attempt: Mapping[str, Any], *, actor: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value or not self.active_case or self.active_case.get("workflow_id") != "agent-assisted":
            raise LifecycleError("execution attempts require the active assigned agent-assisted case")
        if self.active_case.get("status") not in {"active", "paused"}:
            raise LifecycleError("execution attempt cannot be appended to this case state")
        if not isinstance(attempt, Mapping):
            raise LifecycleError("execution attempt evidence must be an object")
        history = self.active_case.setdefault("execution_attempts", [])
        retry = self.frozen_configuration.get("retry_policy", {}) if self.frozen_configuration else {}
        maximum = retry.get("max_attempts") if isinstance(retry, Mapping) else None
        if type(maximum) is not int or len(history) >= maximum:
            raise LifecycleError("frozen execution-attempt allowance is exhausted")
        record = _json_value(dict(attempt))
        if record.get("attempt_sequence") != len(history) + 1:
            raise LifecycleError("execution attempt sequence must be contiguous")
        if not record.get("attempt_id") or any(item.get("attempt_id") == record["attempt_id"] for item in history):
            raise LifecycleError("execution attempt identity is missing or duplicated")
        model = self.frozen_configuration.get("model", {}) if self.frozen_configuration else {}
        allowed = {model.get("digest"), *model.get("approved_replacement_digests", ())} if isinstance(model, Mapping) else set()
        if record.get("model_digest") not in allowed:
            raise LifecycleError("attempt model digest is not approved by the frozen configuration")
        if record.get("status") not in {"in_progress", "completed", "timeout", "invalid_output", "provider_error", "failed"}:
            raise LifecycleError("execution attempt has an unknown status")
        _require_actor(actor, "record model execution evidence", record["attempt_id"])
        history.append(record)
        self.active_case["status"] = "interrupted" if record["status"] == "in_progress" else "active" if record["status"] == "completed" else "paused"
        self._record_event("record_model_attempt", actor, {"case_id": self.active_case["case_id"], **record})

    def finish_active_execution_attempt(self, attempt_id: str, evidence: Mapping[str, Any], *, actor: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value or not self.active_case:
            raise LifecycleError("there is no active case for this model attempt")
        history = self.active_case.get("execution_attempts", [])
        match = next((item for item in history if item.get("attempt_id") == attempt_id), None)
        if match is None or match.get("status") != "in_progress":
            raise LifecycleError("attempt is not an unfinished persisted execution")
        if not isinstance(evidence, Mapping) or evidence.get("status") not in {"completed", "timeout", "invalid_output", "provider_error", "failed"}:
            raise LifecycleError("finished attempt requires a recognized terminal execution status")
        if evidence.get("attempt_sequence") != match.get("attempt_sequence") or evidence.get("model_digest") != match.get("model_digest"):
            raise LifecycleError("finished attempt identity differs from its persisted start record")
        _require_actor(actor, "complete model execution evidence", attempt_id)
        match.update(_json_value(dict(evidence)))
        self.active_case["status"] = "active" if match["status"] == "completed" else "paused"
        self._record_event("complete_model_attempt", actor, {"case_id": self.active_case["case_id"], **match})

    def close_interrupted_attempts(self, *, actor: str, reason: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value or not self.active_case:
            raise LifecycleError("there is no active case with interrupted model attempts")
        unfinished = [item for item in self.active_case.get("execution_attempts", ()) if item.get("status") == "in_progress"]
        if not unfinished:
            return
        _require_actor(actor, reason, self.active_case["case_id"])
        for item in unfinished:
            item["status"] = "failed"
            item["failure_reason"] = "interrupted_execution_outcome_unavailable"
            item["interruption_note"] = reason.strip()
            item["telemetry_completeness"] = "unavailable"
        self.active_case["status"] = "active"
        self._record_event("close_interrupted_model_attempt", actor, {"case_id": self.active_case["case_id"], "attempt_ids": [item["attempt_id"] for item in unfinished]})

    def store_agent_candidate(self, candidate: Mapping[str, Any], *, actor: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value or not self.active_case or self.active_case.get("workflow_id") != "agent-assisted":
            raise LifecycleError("agent candidate requires the active assigned agent-assisted case")
        if self.active_case.get("status") != "active":
            raise LifecycleError("a failed agent case must recover with a valid output before review")
        if not isinstance(candidate, Mapping) or not isinstance(candidate.get("workflow_output"), Mapping):
            raise LifecycleError("candidate must preserve a structured workflow output")
        output = WorkflowOutput.from_dict(candidate["workflow_output"])
        if output.case_id != self.active_case["case_id"] or output.workflow_id != "agent-assisted" or output.processing_status != "completed":
            raise LifecycleError("candidate output does not match the active case or is not valid and completed")
        if not self.active_case.get("execution_attempts") or self.active_case["execution_attempts"][-1].get("status") != "completed":
            raise LifecycleError("a completed candidate requires a completed preserved model attempt")
        _require_actor(actor, "preserve provisional agent candidate", output.case_id)
        self.active_case["agent_candidate"] = _json_value(dict(candidate))
        self._record_event("preserve_agent_candidate", actor, {"case_id": output.case_id})

    def resume_active_case(self, *, actor: str, current_configuration_sha256: str) -> dict[str, Any]:
        if self.stage != LifecycleStage.EXECUTING.value or self.active_case is None:
            raise LifecycleError("there is no interrupted or paused assigned case to resume")
        if current_configuration_sha256 != self.frozen_configuration_sha256:
            raise LifecycleError("configuration drift blocks review resumption")
        if self.active_case.get("status") not in {"paused", "interrupted"}:
            raise LifecycleError("only a paused or interrupted assigned case can resume")
        _require_actor(actor, "resume assigned case", self.active_case["case_id"])
        self.active_case["status"] = "active"
        self.active_case["resumed_at_utc"] = _utc_now()
        self._record_event("resume_assigned_case", actor, {"case_id": self.active_case["case_id"]})
        return dict(self.active_case)

    def mark_active_case_interrupted(self, *, actor: str, reason: str) -> None:
        if self.active_case is None or self.active_case.get("status") not in {"active", "paused", "interrupted"}:
            raise LifecycleError("no persisted case operation can be marked interrupted")
        self.checkpoint_active_case(status="interrupted", actor=actor, note=reason)

    def _next_assignment(self) -> dict[str, Any] | None:
        ordered = sorted(self.assignments, key=lambda item: (BLOCK_SEQUENCE.index(item["block_id"]), item["presentation_position"]))
        index = len(self.terminal_cases)
        return dict(ordered[index]) if index < len(ordered) else None

    def record_terminal_case(self, *, case_id: str, workflow_id: str, block_id: str, terminal_status: str, decision: str | None, evidence: Mapping[str, Any], actor: str, current_configuration_sha256: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value:
            raise LifecycleError("case submissions require an active controlled execution")
        if current_configuration_sha256 != self.frozen_configuration_sha256:
            raise LifecycleError("configuration drift blocks case submission")
        if terminal_status not in TERMINAL_STATES:
            raise LifecycleError("unsupported terminal state")
        if case_id in self.terminal_cases:
            raise LifecycleError("case is already terminal and locked")
        expected = self._next_assignment()
        if expected is None:
            raise LifecycleError("all assigned cases are already terminal")
        if (case_id, workflow_id, block_id) != (expected["case_id"], expected["workflow_id"], expected["block_id"]):
            raise LifecycleError("submission does not match the next frozen block assignment")
        if self.active_case is None or self.active_case.get("case_id") != case_id or self.active_case.get("status") != "active":
            raise LifecycleError("case must be explicitly active or resumed before submission")
        if terminal_status == "completed" and decision not in {Decision.ACCEPT.value, Decision.ESCALATE.value}:
            raise LifecycleError("completed cases require exactly one Accept or Escalate decision")
        if terminal_status == "technical_failure" and decision is not None:
            raise LifecycleError("technical failure cannot receive a business disposition")
        if not isinstance(evidence, Mapping):
            raise LifecycleError("terminal evidence must be an object")
        attempts = evidence.get("execution_attempts", self.active_case.get("execution_attempts", ())) if self.active_case else ()
        active_attempts = self.active_case.get("execution_attempts", ()) if self.active_case else ()
        if evidence.get("execution_attempts") is not None and list(evidence["execution_attempts"]) != list(active_attempts):
            raise LifecycleError("terminal evidence attempts differ from the persisted active attempt history")
        if workflow_id == "agent-assisted":
            if not isinstance(attempts, (list, tuple)) or not attempts:
                raise LifecycleError("agent cases must preserve every model attempt, including terminal failures")
            retry_policy = self.frozen_configuration.get("retry_policy", {}) if self.frozen_configuration else {}
            max_attempts = retry_policy.get("max_attempts") if isinstance(retry_policy, Mapping) else None
            if type(max_attempts) is not int or len(attempts) > max_attempts:
                raise LifecycleError("model attempt history exceeds or lacks the frozen attempt limit")
            attempt_ids: set[str] = set()
            model = self.frozen_configuration.get("model", {}) if self.frozen_configuration else {}
            allowed_digests = {model.get("digest"), *model.get("approved_replacement_digests", ())} if isinstance(model, Mapping) else set()
            for sequence, attempt in enumerate(attempts, 1):
                if not isinstance(attempt, Mapping) or attempt.get("attempt_sequence") != sequence:
                    raise LifecycleError("model attempt history must preserve contiguous sequence numbers")
                attempt_id = attempt.get("attempt_id")
                if not isinstance(attempt_id, str) or not attempt_id or attempt_id in attempt_ids:
                    raise LifecycleError("model attempt history has missing or duplicate attempt IDs")
                attempt_ids.add(attempt_id)
                if attempt.get("status") not in {"completed", "timeout", "invalid_output", "provider_error", "failed"}:
                    raise LifecycleError("model attempt history contains an unknown status")
                if attempt.get("model_digest") not in allowed_digests:
                    raise LifecycleError("attempt model digest is not in the frozen primary/replacement configuration")
            if terminal_status == "completed" and attempts[-1].get("status") != "completed":
                raise LifecycleError("completed agent cases require a valid final execution attempt")
            if terminal_status == "technical_failure" and attempts[-1].get("status") == "completed":
                raise LifecycleError("a completed valid model attempt cannot be closed as a technical failure")
        elif attempts:
            raise LifecycleError("manual cases cannot contain model execution attempts")
        if terminal_status == "completed":
            output = evidence.get("workflow_output")
            if not isinstance(output, Mapping) or output.get("case_id") != case_id or output.get("workflow_id") != workflow_id or output.get("decision") != decision:
                raise LifecycleError("completed case evidence must preserve its matching workflow output")
        _require_actor(actor, "submit assigned case", case_id)
        prior_stage = self.stage
        captured = {
            "case_id": case_id, "workflow_id": workflow_id, "block_id": block_id,
            "terminal_status": terminal_status, "decision": decision,
            "evidence": _json_value({**dict(evidence), "execution_attempts": list(attempts)}), "locked": True, "locked_at_utc": _utc_now(),
        }
        captured["evidence_sha256"] = sha256_commitment(captured)
        self.terminal_cases[case_id] = captured
        self.active_case = None
        self._record_event("lock_terminal_case", actor, {"case_id": case_id, "terminal_status": terminal_status, "evidence_sha256": captured["evidence_sha256"]})

    def lock_execution(self, *, actor: str, explicit_confirmation: str) -> None:
        if self.stage != LifecycleStage.EXECUTING.value:
            raise LifecycleError("only an active execution can be closed")
        if self.active_case is not None:
            raise LifecycleError("active or interrupted case must be explicitly terminally closed before execution lock")
        if len(self.assignments) != 24 or len(self.terminal_cases) != 24 or set(self.terminal_cases) != {item["case_id"] for item in self.assignments}:
            raise LifecycleError("all 24 unique assigned cases must reach terminal states before execution lock")
        for case_id, terminal in self.terminal_cases.items():
            candidate = dict(terminal)
            digest = candidate.pop("evidence_sha256", None)
            if not terminal.get("locked") or digest != sha256_commitment(candidate):
                raise LifecycleError(f"terminal evidence is not validly locked for {case_id}")
        if explicit_confirmation != f"LOCK RESULTS {self.run_id}":
            raise LifecycleError("execution-lock confirmation phrase does not match this run")
        _require_actor(actor, "lock terminal execution records", explicit_confirmation)
        prior_stage = self.stage
        self.stage = LifecycleStage.LOCKED.value
        self._record_event("lock_execution", actor, {"terminal_case_count": 24}, from_stage=prior_stage)

    def authorize_reference_release(self, *, actor: str, explicit_confirmation: str, evidence_locator: str) -> None:
        if self.stage != LifecycleStage.LOCKED.value:
            raise LifecycleError("reference release is blocked until every assigned case is terminal and locked")
        if explicit_confirmation != f"RELEASE REFERENCES {self.run_id}":
            raise LifecycleError("reference-release confirmation phrase does not match this run")
        _require_actor(actor, "authorize reference-answer release", evidence_locator)
        prior_stage = self.stage
        self.release_authorization = {"actor": actor.strip(), "evidence_locator": evidence_locator.strip(), "released_at_utc": _utc_now()}
        self.stage = LifecycleStage.RELEASED.value
        self._record_event("authorize_reference_release", actor, self.release_authorization, from_stage=prior_stage)

    def verify_released_references(self, store: "EvaluationStore", *, actor: str) -> dict[str, Any]:
        if self.stage != LifecycleStage.RELEASED.value or self.commitment_metadata is None:
            raise LifecycleError("commitment verification requires authorized reference release")
        _require_actor(actor, "verify released reference answers", self.run_id)
        protected = store._protected_for(self)
        reference_answers = protected.get("reference_answers")
        if not isinstance(reference_answers, Mapping):
            raise LifecycleError("protected reference artifact is malformed")
        reviewer = store._reviewer_artifact_for(self)
        reviewer_cases = reviewer.get("cases")
        if not isinstance(reviewer_cases, list):
            raise LifecycleError("reviewer assignment artifact is malformed")
        reviewer_payload: dict[str, Any] = {}
        source_payload: dict[str, Any] = {}
        for item in reviewer_cases:
            if not isinstance(item, Mapping) or not isinstance(item.get("invoice"), Mapping):
                raise LifecycleError("reviewer case artifact is malformed")
            case_id = item.get("case_id")
            if not isinstance(case_id, str) or case_id in reviewer_payload:
                raise LifecycleError("reviewer case artifact has invalid or duplicate IDs")
            source_payload[case_id] = item["invoice"]
            reviewer_payload[case_id] = {
                "workflow_id": item.get("workflow_id"), "block_id": item.get("block_id"),
                "presentation_position": item.get("presentation_position"), "invoice": item["invoice"],
            }
        observed = {
            "reference_sha256": sha256_commitment(reference_answers),
            "source_sha256": sha256_commitment({key: source_payload[key] for key in sorted(source_payload)}),
            "assignment_sha256": sha256_commitment({key: reviewer_payload[key] for key in sorted(reviewer_payload)}),
            "manifest_sha256": sha256_commitment(protected.get("manifest")),
        }
        digest = observed["reference_sha256"]
        expected = str(self.commitment_metadata["reference_sha256"])
        valid = all(observed.get(key) == self.commitment_metadata.get(key) for key in observed) and verify_commitment(reference_answers, expected)
        self.verification_record = {
            "status": "verified" if valid else "failed", "expected_sha256": expected,
            "observed_sha256": digest, "artifact_sha256": observed, "verified_at_utc": _utc_now(), "actor": actor.strip(),
            "custody_proven": False,
        }
        prior_stage = self.stage
        if not valid:
            self._record_event("verify_reference_commitment_failed", actor, self.verification_record, from_stage=prior_stage)
            raise LifecycleError("released reference artifact does not match the pre-execution commitment; scoring remains blocked")
        self.stage = LifecycleStage.VERIFIED.value
        self._record_event("verify_reference_commitment", actor, self.verification_record, from_stage=prior_stage)
        return dict(self.verification_record)

    def score_locked_cases(self, store: "EvaluationStore", *, actor: str) -> dict[str, Any]:
        if self.stage != LifecycleStage.VERIFIED.value or not self.verification_record or self.verification_record.get("status") != "verified":
            raise LifecycleError("scoring requires terminal locks, authorized release, and successful commitment verification")
        _require_actor(actor, "score verified locked cases", self.run_id)
        protected = store._protected_for(self)
        answers = protected["reference_answers"]
        for case_id, terminal in self.terminal_cases.items():
            candidate = dict(terminal)
            digest = candidate.pop("evidence_sha256", None)
            if digest != sha256_commitment(candidate):
                raise LifecycleError(f"locked evidence fingerprint mismatch for {case_id}; scoring is blocked")
        case_scores: dict[str, Any] = {}
        for case_id, terminal in self.terminal_cases.items():
            if terminal["terminal_status"] == "technical_failure":
                case_scores[case_id] = {"terminal_status": "technical_failure", "scored": False, "outcome": None}
                continue
            output_data = terminal["evidence"].get("workflow_output")
            if not isinstance(output_data, Mapping):
                raise LifecycleError(f"completed case {case_id} has no preserved workflow output")
            output = WorkflowOutput.from_dict(output_data)
            reference = ReferenceAnswer.from_dict(answers[case_id])
            score = score_workflow_output(reference, output, workflow_id=terminal["workflow_id"])
            case_scores[case_id] = _json_value(score)
        manifest = protected.get("manifest", {})
        operational = manifest.get("category", {}) if isinstance(manifest, Mapping) else {}
        top_level = manifest.get("top_level_category", {}) if isinstance(manifest, Mapping) else {}
        if not top_level and operational:
            parent = {"routine": "routine", "benign_discrepancy": "discrepancy_signals", "material_discrepancy": "discrepancy_signals", "exception": "exceptions"}
            top_level = {case_id: parent[category] for case_id, category in operational.items() if category in parent}
        category_aggregation = {
            "top_level": _aggregate_category_scores(self.terminal_cases, case_scores, top_level),
            "operational_case_type": _aggregate_category_scores(self.terminal_cases, case_scores, operational),
        }
        score_export = {
            "run_id": self.run_id, "dataset_id": self.dataset_id,
            "frozen_configuration_sha256": self.frozen_configuration_sha256,
            "commitment": dict(self.commitment_metadata), "verification": dict(self.verification_record),
            "terminal_evidence": {key: dict(value) for key, value in sorted(self.terminal_cases.items())},
            "case_scores": case_scores, "category_aggregation": category_aggregation,
            "scoring_semantics": "existing Handoff 2 material-field scorer",
            "created_at_utc": _utc_now(), "custody_proven": False,
        }
        score_export["economic_reconstruction"] = self._reconstruct_economics(store, protected, answers)
        score_export = _json_value(score_export)
        digest = sha256_commitment(score_export)
        prior_stage = self.stage
        self.scored_export = {"sha256": digest, "case_scores": case_scores, "created_at_utc": score_export["created_at_utc"]}
        self.scored_export_payload = score_export
        self.stage = LifecycleStage.SCORED.value
        self._record_event("score_and_export", actor, {"scored_export_sha256": digest, "case_count": len(case_scores)}, from_stage=prior_stage)
        return score_export

    def _reconstruct_economics(self, store: "EvaluationStore", protected: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
        from .economics import reconstruct_session_economics
        from .results import derived_measurement_export
        from .workbench import DecisionRecord, WorkbenchSession

        reviewer = store._reviewer_artifact_for(self)
        invoices = {
            item["case_id"]: contract_from_dict("invoice_input", item["invoice"])
            for item in reviewer.get("cases", ()) if isinstance(item, Mapping)
        }
        references = {case_id: ReferenceAnswer.from_dict(value) for case_id, value in answers.items()}
        settings = dict((self.frozen_configuration or {}).get("economics", {}))
        sessions: dict[str, WorkbenchSession] = {}
        for workflow_id in ("manual", "agent-assisted"):
            assignments = [item for item in self.assignments if item["workflow_id"] == workflow_id]
            ordered = sorted(assignments, key=lambda item: (BLOCK_SEQUENCE.index(item["block_id"]), item["presentation_position"]))
            case_ids = [item["case_id"] for item in ordered]
            session = WorkbenchSession(
                session_id=f"{self.run_id}-{workflow_id}", mode="evaluation",
                case_ids=case_ids, presentation_order=case_ids, workflow_id=workflow_id,
                settings=settings, configuration_sha256=self.frozen_configuration_sha256,
            )
            for case_id in case_ids:
                terminal = self.terminal_cases[case_id]
                evidence = terminal["evidence"]
                status = terminal["terminal_status"]
                workflow_output = dict(evidence.get("workflow_output") or {"processing_status": "failed"})
                output = {
                    "output": workflow_output,
                    "reviewed_output": workflow_output,
                    "source_invoice": contract_to_dict(invoices[case_id]),
                    "events": list(evidence.get("events", ())),
                    "execution_records": list(evidence.get("execution_records", ())),
                    "terminal_status": status,
                }
                decision = terminal["decision"] or "technical_failure"
                session.completed[case_id] = DecisionRecord(
                    case_id, workflow_id, decision, terminal["locked_at_utc"], output,
                    locked=True, evidence_sha256=terminal.get("evidence_sha256"),
                )
                if evidence.get("review_interval"):
                    session.review_intervals[case_id] = [dict(evidence["review_interval"])]
                if workflow_id == "agent-assisted":
                    session.execution_attempts[case_id] = [
                        {
                            "attempt_id": attempt["attempt_id"],
                            "attempt_sequence": attempt["attempt_sequence"],
                            "status": "completed" if attempt["status"] == "completed" else "failed",
                            "failure_reason": attempt.get("failure_reason"),
                            "recovery_reason": attempt.get("recovery_reason"),
                            "payload": {
                                "execution_records": [attempt["provider_record"]] if attempt.get("provider_record") else [],
                                "events": list(attempt.get("events", ())),
                                "output": {"processing_status": "completed" if attempt["status"] == "completed" else "failed"},
                            },
                        }
                        for attempt in evidence.get("execution_attempts", ())
                    ]
            sessions[workflow_id] = session
        summaries = {key: reconstruct_session_economics(session, references, invoices) for key, session in sessions.items()}
        measurements = {
            key: derived_measurement_export(session, references, invoices)
            for key, session in sessions.items()
        }
        return {"workflow_summaries": summaries, "derived_case_measurements": measurements}

    def _record_event(self, action: str, actor: str, payload: Mapping[str, Any], *, from_stage: str | None = None) -> None:
        event = {
            "sequence": len(self.audit_events) + 1, "action": action, "from_stage": from_stage or self.stage,
            "to_stage": self.stage, "actor": actor.strip(), "timestamp_utc": _utc_now(),
            "payload_sha256": sha256_commitment(dict(payload)),
        }
        self.audit_events.append(event)
        self.updated_at_utc = event["timestamp_utc"]


class EvaluationStore:
    """Local protected, append-oriented storage; no deletion API is provided."""

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            configured = os.environ.get("SWE_EVALUATION_DIR")
            root = configured or (Path.home() / ".synthetic-work-economics-lab" / "evaluation")
        self.root = Path(root).expanduser()
        if self.root.is_symlink():
            raise LifecycleError("protected evaluation storage cannot be a symbolic link")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.root.chmod(0o700)
        except OSError:
            pass

    def create(self, record: EvaluationLifecycle) -> None:
        if self.path(record.run_id).exists():
            raise LifecycleError("evaluation run already exists")
        self.save(record)

    def list_runs(self) -> tuple[EvaluationLifecycle, ...]:
        records = []
        for path in sorted(self.root.glob("run-*.lifecycle.json")):
            if path.is_symlink():
                raise LifecycleError("lifecycle state cannot be a symbolic link")
            record = self.load(path.name.removesuffix(".lifecycle.json"))
            records.append(record)
        return tuple(records)

    def save(self, record: EvaluationLifecycle) -> None:
        path = self.path(record.run_id)
        lock_path = self.root / f".{record.run_id}.lock"
        with lock_path.open("a+b") as lock:
            try:
                lock_path.chmod(0o600)
            except OSError:
                pass
            with _exclusive_session_lock(lock):
                current_revision = 0
                if path.exists():
                    current = self.load(record.run_id)
                    current_revision = current.storage_revision
                if record.storage_revision != current_revision:
                    raise LifecycleError("stale lifecycle state cannot overwrite a newer revision")
                record.storage_revision += 1
                self._atomic_write(path, asdict(record))

    def load(self, run_id: str) -> EvaluationLifecycle:
        path = self.path(run_id)
        if path.is_symlink():
            raise LifecycleError("lifecycle state cannot be a symbolic link")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise LifecycleError("lifecycle state must be a JSON object")
        data["assignments"] = tuple(data.get("assignments", ()))
        return EvaluationLifecycle(**data)

    def path(self, run_id: str) -> Path:
        if not re.fullmatch(r"run-[a-f0-9]{24}", run_id):
            raise LifecycleError("invalid lifecycle run identifier")
        return self.root / f"{run_id}.lifecycle.json"

    def reviewer_material(self, record: EvaluationLifecycle) -> dict[str, Any]:
        if record.stage not in {LifecycleStage.EXECUTING.value, LifecycleStage.LOCKED.value, LifecycleStage.RELEASED.value, LifecycleStage.VERIFIED.value, LifecycleStage.SCORED.value}:
            raise LifecycleError("reviewer materials are unavailable before commitment registration and execution start")
        assignment = record._next_assignment()
        if assignment is None:
            raise LifecycleError("there is no unsubmitted assigned case")
        artifact = self._reviewer_artifact_for(record)
        for item in artifact.get("cases", ()):
            if isinstance(item, Mapping) and item.get("case_id") == assignment["case_id"]:
                return dict(item)
        raise LifecycleError("the next assigned case is missing from reviewer storage")

    def references_after_release(self, record: EvaluationLifecycle) -> dict[str, Any]:
        if record.stage not in {LifecycleStage.RELEASED.value, LifecycleStage.VERIFIED.value, LifecycleStage.SCORED.value}:
            raise LifecycleError("reference answers are protected until authorized release")
        return self._protected_for(record).get("reference_answers", {})

    def _protected_for(self, record: EvaluationLifecycle) -> dict[str, Any]:
        if not isinstance(record.protected_artifacts, Mapping) or not isinstance(record.protected_artifacts.get("protected"), Mapping):
            raise LifecycleError("protected evaluation artifacts are unavailable or incomplete")
        return dict(record.protected_artifacts["protected"])

    def _reviewer_artifact_for(self, record: EvaluationLifecycle) -> dict[str, Any]:
        if not isinstance(record.protected_artifacts, Mapping) or not isinstance(record.protected_artifacts.get("reviewer"), Mapping):
            raise LifecycleError("reviewer assignment artifact is unavailable or incomplete")
        return dict(record.protected_artifacts["reviewer"])

    def reproducibility_export(self, run_id: str) -> dict[str, Any]:
        record = self.load(run_id)
        if record.stage != LifecycleStage.SCORED.value or record.scored_export_payload is None:
            raise LifecycleError("reproducibility export requires verified scoring")
        if not record.protected_artifacts:
            raise LifecycleError("sealed artifacts are missing")
        return {
            "export_version": "1.0",
            "run_kind": record.run_kind,
            "lifecycle": asdict(record),
            "protected_artifacts": record.protected_artifacts,
            "scored_results": record.scored_export_payload,
            "custody_proven": False,
        }

    def pre_execution_commitment_export(self, run_id: str) -> dict[str, Any]:
        record = self.load(run_id)
        if record.stage not in {LifecycleStage.SEALED.value, LifecycleStage.COMMITTED.value, LifecycleStage.EXECUTING.value}:
            raise LifecycleError("pre-execution commitment metadata is available only after a population is sealed")
        if not record.commitment_metadata:
            raise LifecycleError("sealed reference commitment metadata is missing")
        return {
            "export_version": "1.0",
            "run_id": record.run_id,
            "dataset_id": record.dataset_id,
            "algorithm": record.commitment_metadata.get("algorithm"),
            "reference_sha256": record.commitment_metadata.get("reference_sha256"),
            "canonical_size": record.commitment_metadata.get("canonical_size"),
            "source_sha256": record.commitment_metadata.get("source_sha256"),
            "assignment_sha256": record.commitment_metadata.get("assignment_sha256"),
            "manifest_sha256": record.commitment_metadata.get("manifest_sha256"),
            "frozen_configuration_sha256": record.frozen_configuration_sha256,
            "generator_version": record.commitment_metadata.get("generator_version"),
            "artifact_class": record.run_kind,
            "seed_hex": None,
            "reference_answers": None,
        }

    def _read_json(self, path: Path) -> dict[str, Any]:
        if path.is_symlink():
            raise LifecycleError("protected artifact cannot be a symbolic link")
        value = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise LifecycleError("stored artifact must be a JSON object")
        return value

    @staticmethod
    def _atomic_write(path: Path, value: Mapping[str, Any]) -> None:
        payload = canonical_json_bytes(dict(value)) + b"\n"
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            if os.name == "posix" and hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "wb")
            fd = None
            with handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
            if os.name == "posix":
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
        finally:
            try:
                if fd is not None:
                    os.close(fd)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)


class EvaluationCoordinator:
    """Single-file transaction coordinator for persisted lifecycle transitions.

    Protected, reviewer, lifecycle, terminal, and scored evidence is stored in
    one versioned JSON record. Each transition works on a detached snapshot;
    a failed transition is discarded, and a stale revision cannot overwrite a
    concurrent winner. The local file boundary is not independent custody.
    """

    _TRANSITIONS = {
        "approve_decision", "freeze", "seal_population", "register_commitment",
        "start_execution", "begin_assigned_case", "checkpoint_active_case",
        "record_active_execution_attempt", "finish_active_execution_attempt", "close_interrupted_attempts",
        "store_agent_candidate", "resume_active_case",
        "mark_active_case_interrupted", "record_terminal_case",
        "lock_execution", "authorize_reference_release", "verify_released_references",
        "score_locked_cases",
    }

    def __init__(self, store: EvaluationStore, *, public_mode: bool = False) -> None:
        self.store = store
        self.public_mode = public_mode

    def create_preparation(self, protocol_version: str, *, development_fixture: bool = False) -> EvaluationLifecycle:
        if self.public_mode:
            raise LifecycleError("public demonstration deployments cannot create evaluation lifecycle records")
        record = EvaluationLifecycle.new(protocol_version, development_fixture=development_fixture)
        self.store.create(record)
        return self.store.load(record.run_id)

    def transition(self, run_id: str, operation: str, **kwargs: Any) -> tuple[EvaluationLifecycle, Any]:
        if self.public_mode:
            raise LifecycleError("public demonstration deployments cannot advance evaluation lifecycle")
        if operation not in self._TRANSITIONS:
            raise LifecycleError("unsupported evaluation lifecycle transition")
        current = self.store.load(run_id)
        candidate = copy.deepcopy(current)
        try:
            if operation == "seal_population":
                result = candidate.seal_population(kwargs.pop("population"), self.store, **kwargs)
            elif operation == "verify_released_references":
                result = candidate.verify_released_references(self.store, **kwargs)
            elif operation == "score_locked_cases":
                result = candidate.score_locked_cases(self.store, **kwargs)
            elif operation == "approve_decision":
                result = candidate.approve_decision(**kwargs)
            else:
                result = getattr(candidate, operation)(**kwargs)
        except LifecycleError:
            # Preserve an explicit failed commitment verification as evidence,
            # while keeping scoring and stage advancement blocked.
            if operation == "verify_released_references" and candidate.verification_record and candidate.verification_record.get("status") == "failed":
                self.store.save(candidate)
            raise
        self.store.save(candidate)
        return self.store.load(run_id), result

def _validate_freeze_configuration(configuration: Mapping[str, Any]) -> None:
    required = (
        "repository", "application", "dependencies", "workflow", "business_rules", "field_registry",
        "schemas", "prompt", "scoring", "behavioral_materiality", "financial_exposure", "matching",
        "generation", "allocation", "model", "runtime", "requested_inference_settings",
        "runtime_confirmed_settings", "retry_policy", "human_effort", "economics", "serialization",
    )
    missing = [key for key in required if key not in configuration]
    if missing:
        raise LifecycleError("freeze configuration is incomplete: " + ", ".join(missing))
    repository = configuration["repository"]
    if not isinstance(repository, Mapping) or not re.fullmatch(r"[0-9a-f]{40}", str(repository.get("commit", ""))):
        raise LifecycleError("freeze requires the exact repository commit")
    if repository.get("working_tree_clean") is not True:
        raise LifecycleError("freeze requires a clean, verified working tree")
    dependencies = configuration["dependencies"]
    if not isinstance(dependencies, Mapping) or not dependencies.get("lock_sha256") or not dependencies.get("versions"):
        raise LifecycleError("freeze requires recorded dependency versions and a lock fingerprint")
    model = configuration["model"]
    if not isinstance(model, Mapping) or any(not model.get(key) for key in ("identifier", "digest", "quantization", "parameter_size")):
        raise LifecycleError("freeze requires selected model identity, digest, quantization, and parameter size")
    replacement_digests = model.get("approved_replacement_digests", ())
    if not isinstance(replacement_digests, (list, tuple)) or any(not isinstance(item, str) or not item for item in replacement_digests):
        raise LifecycleError("approved replacement model digests must be an explicit sequence of non-empty strings")
    runtime = configuration["runtime"]
    if not isinstance(runtime, Mapping) or not runtime.get("name") or not runtime.get("version"):
        raise LifecycleError("freeze requires the actual inference runtime and version")
    requested = configuration["requested_inference_settings"]
    confirmed = configuration["runtime_confirmed_settings"]
    if not isinstance(requested, Mapping) or not isinstance(confirmed, Mapping):
        raise LifecycleError("requested and runtime-confirmed inference settings must be separate objects")
    required_requested = {"temperature", "num_predict", "timeout_seconds", "context_window", "seed"}
    if not required_requested.issubset(requested):
        raise LifecycleError("freeze requires explicit requested temperature, generation limit, timeout, context-window, and seed settings; use null when not configured")
    if confirmed.get("status") not in {"confirmed", "unavailable"} or "settings" not in confirmed:
        raise LifecycleError("runtime-confirmed settings must state confirmed or unavailable evidence")
    if confirmed.get("status") == "confirmed" and not isinstance(confirmed.get("settings"), Mapping):
        raise LifecycleError("confirmed runtime settings must include the observed settings object")
    if confirmed.get("status") == "unavailable" and confirmed.get("settings") is not None:
        raise LifecycleError("unavailable runtime settings cannot contain fabricated observations")
    if not isinstance(configuration["matching"], Mapping) or configuration["matching"].get("status") != "researcher_approved":
        raise LifecycleError("matching criteria are not approved for freeze")
    retry = configuration["retry_policy"]
    if not isinstance(retry, Mapping) or type(retry.get("max_attempts")) is not int or retry["max_attempts"] < 1:
        raise LifecycleError("freeze requires a bounded positive maximum-attempt policy")
    if type(retry.get("max_retries")) is not int or retry["max_retries"] < 0 or retry["max_attempts"] != retry["max_retries"] + 1:
        raise LifecycleError("frozen retry count and maximum attempts are inconsistent")


def _require_actor(actor: str, rationale: str, evidence_locator: str) -> None:
    if not isinstance(actor, str) or not actor.strip() or not isinstance(rationale, str) or not rationale.strip() or not isinstance(evidence_locator, str) or not evidence_locator.strip():
        raise LifecycleError("an identified researcher, rationale, and evidence locator are required")


def _aggregate_category_scores(terminals: Mapping[str, Mapping[str, Any]], scores: Mapping[str, Any], labels: Mapping[str, str]) -> dict[str, Any]:
    """Aggregate released scores by a protected category label."""
    result: dict[str, Any] = {}
    for label in sorted(set(labels.values())):
        case_ids = [case_id for case_id, category in labels.items() if category == label]
        counts = {"correctly_accepted": 0, "correctly_escalated": 0, "incorrectly_accepted": 0, "incorrectly_escalated": 0}
        terminal_failures = 0
        for case_id in case_ids:
            score = scores.get(case_id, {})
            if terminals.get(case_id, {}).get("terminal_status") == "technical_failure":
                terminal_failures += 1
            outcome = score.get("outcome") if isinstance(score, Mapping) else None
            if outcome in counts:
                counts[outcome] += 1
        result[label] = {
            "assigned_cases": len(case_ids), "terminal_technical_failures": terminal_failures,
            "scored_business_dispositions": sum(counts.values()), "outcomes": counts,
        }
    return result


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return format(value, "f")
    if is_dataclass(value):
        return _json_value(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value
