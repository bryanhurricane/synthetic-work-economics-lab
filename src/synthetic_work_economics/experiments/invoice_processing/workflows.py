"""Practice-only manual and agent-assisted workflow boundaries."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable, Protocol

from .contracts import (
    Applicability, Decision, EscalationReason, EventLog, FieldClassification,
    FieldState, InvoiceInput, Outcome, WorkflowOutput,
    FIELD_REGISTRY,
)
from .rules import RuleEvaluation, evaluate_invoice


@dataclass(frozen=True)
class RetryPolicy:
    """Candidate policy to freeze before evaluation generation."""

    max_agent_attempts: int = 1
    max_retries: int = 0
    retry_eligibility: str = "provider_transient_error_only"
    timeout_seconds: int = 180
    stop_on_valid_output: bool = True
    escalation_on_failure: bool = True

    def __post_init__(self) -> None:
        if self.max_agent_attempts < 1 or self.max_retries < 0 or self.timeout_seconds < 1:
            raise ValueError("retry limits and timeout must be positive/nonnegative")


@dataclass(frozen=True)
class WorkflowRun:
    case_id: str
    workflow_id: str
    output: WorkflowOutput
    events: tuple[EventLog, ...]
    execution_records: tuple[object, ...] = ()
    initial_output: WorkflowOutput | None = None
    reviewer_modified_output: WorkflowOutput | None = None
    initial_validation: object | None = None
    final_validation: object | None = None
    initial_grounding: object | None = None
    final_grounding: object | None = None


@dataclass(frozen=True)
class AgentExecution:
    output: WorkflowOutput
    execution_record: object | None = None
    inference_cost: Decimal | None = None


class AgentExecutor(Protocol):
    def execute(self, invoice: InvoiceInput, *, attempt: int) -> AgentExecution:
        """Produce workflow output without access to any reference answer."""


Reviewer = Callable[[InvoiceInput, WorkflowOutput], WorkflowOutput]


def _timestamp(value: str | None = None) -> str:
    return value or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _equivalent_value(left: object, right: object) -> bool:
    """Compare reviewer values after the contract's permitted normalization."""
    if left is None or right is None:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, str) and isinstance(right, str):
        if not left.strip() and not right.strip():
            return True
        try:
            return Decimal(left.strip()) == Decimal(right.strip())
        except Exception:
            return left.strip() == right.strip()
    if isinstance(left, str) and isinstance(right, (list, tuple, dict)):
        try:
            return _equivalent_value(json.loads(left), right)
        except (json.JSONDecodeError, TypeError):
            return False
    if isinstance(right, str) and isinstance(left, (list, tuple, dict)):
        return _equivalent_value(right, left)
    if isinstance(left, (int, float, Decimal)) and isinstance(right, (int, float, Decimal)):
        return Decimal(str(left)) == Decimal(str(right))
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        return len(left) == len(right) and all(_equivalent_value(a, b) for a, b in zip(left, right))
    return left == right


def _state(classification: FieldClassification, value: object, *, unresolved: str | None = None, waived: str | None = None) -> FieldState:
    if waived is not None:
        return FieldState(classification, Applicability.WAIVED, reason=waived)
    return FieldState(classification, Applicability.APPLICABLE, extracted=value, validated=value if value is not None else None, unresolved=unresolved)


def field_states_from_invoice(invoice: InvoiceInput) -> dict[str, FieldState]:
    """Preserve known source values in a workflow output."""
    states = {
        "supplier.name": _state(FieldClassification.REQUIRED, invoice.supplier.get("name"), unresolved="missing from source" if not invoice.supplier.get("name") else None),
        "invoice_id": _state(FieldClassification.REQUIRED, invoice.invoice_id, unresolved="missing from source" if not invoice.invoice_id else None),
        "invoice_date": _state(FieldClassification.REQUIRED, invoice.invoice_date, unresolved="missing from source" if not invoice.invoice_date else None),
        "line_items": _state(FieldClassification.REQUIRED, len(invoice.line_items), unresolved="no line items in source" if not invoice.line_items else None),
        "subtotal": _state(FieldClassification.REQUIRED, invoice.subtotal, unresolved="missing from source" if invoice.subtotal is None else None),
        "tax": _state(FieldClassification.REQUIRED, invoice.tax, unresolved="missing from source" if invoice.tax is None else None),
        "total": _state(FieldClassification.REQUIRED, invoice.total, unresolved="missing from source" if invoice.total is None else None),
        "currency": _state(FieldClassification.REQUIRED, invoice.currency, unresolved="missing from source" if invoice.currency is None else None),
    }
    for index, line in enumerate(invoice.line_items):
        for name in ("description", "quantity", "unit_price", "amount", "item_id", "ordered_quantity", "shipment_quantity", "ambiguous"):
            value = getattr(line, name)
            spec = FIELD_REGISTRY[f"line_items.{name}"]
            states[f"line_items[{index}].{name}"] = _state(
                spec.classification, value,
                unresolved=f"missing from source" if value is None and name not in {"item_id", "ordered_quantity", "shipment_quantity", "ambiguous"} else None,
            )
    # Applicability describes whether the source-fidelity field is in scope.
    # The $1,000 possession requirement is evaluated separately by business
    # rules, so an optional source PO must still survive in the workflow state.
    po_required = invoice.total is None or invoice.total >= Decimal("1000.00")
    states["purchase_order_id"] = _state(
        FieldClassification.CONDITIONALLY_REQUIRED, invoice.purchase_order_id,
        unresolved="missing from source" if po_required and not invoice.purchase_order_id else None,
    )
    states["supporting_documents"] = _state(FieldClassification.CONDITIONALLY_REQUIRED, list(invoice.supporting_documents), waived="no supporting-document rule triggered" if not invoice.supporting_documents else None)
    return states


def empty_field_states(invoice: InvoiceInput, reason: str) -> dict[str, FieldState]:
    """Create an unresolved output without copying any source values."""
    states = {name: FieldState(spec.classification, Applicability.APPLICABLE, unresolved=reason) for name, spec in FIELD_REGISTRY.items()}
    for index, line in enumerate(invoice.line_items):
        for name in ("description", "quantity", "unit_price", "amount", "item_id", "ordered_quantity", "shipment_quantity", "ambiguous"):
            registry_name = f"line_items.{name}"
            states[f"line_items[{index}].{name}"] = FieldState(FIELD_REGISTRY[registry_name].classification, Applicability.APPLICABLE, unresolved=reason)
    return states


def output_from_evaluation(invoice: InvoiceInput, workflow_id: str, evaluation: RuleEvaluation) -> WorkflowOutput:
    return WorkflowOutput(
        case_id=invoice.case_id, workflow_id=workflow_id, fields=field_states_from_invoice(invoice),
        validation_results=tuple(str(reason.value) for reason in evaluation.triggered_rules),
        discrepancy_indicators=tuple(str(reason.value) for reason in evaluation.triggered_rules),
        decision=evaluation.decision, primary_escalation_reason=evaluation.primary_reason,
        secondary_escalation_reasons=evaluation.secondary_reasons,
        required_escalation_fields={"missing_fields": list(evaluation.required_fields_missing)},
    )


def _base_events(invoice: InvoiceInput, workflow_id: str, timestamp_utc: str) -> list[EventLog]:
    return [EventLog(invoice.case_id, workflow_id, "input_received", timestamp_utc)]


class ManualWorkflow:
    """Manual boundary requiring an explicit human-submitted output."""

    workflow_id = "manual"

    def process(self, invoice: InvoiceInput, *, output: WorkflowOutput, timestamp_utc: str, human_effort_ms: Decimal = Decimal("0"), processing_duration_ms: Decimal | None = None) -> WorkflowRun:
        if output.case_id != invoice.case_id or output.workflow_id != self.workflow_id:
            raise ValueError("manual output must match invoice case and workflow")
        from .verification import validate_workflow_output
        from .grounding import ground_workflow_output
        validation, _ = validate_workflow_output(invoice, output)
        grounding = ground_workflow_output(invoice, output)
        events = _base_events(invoice, self.workflow_id, timestamp_utc)
        events.append(EventLog(invoice.case_id, self.workflow_id, "source_grounding", timestamp_utc, processing_duration_ms=grounding.duration_ms))
        events.append(EventLog(invoice.case_id, self.workflow_id, "deterministic_validation", timestamp_utc, processing_duration_ms=validation.duration_ms))
        events.append(EventLog(invoice.case_id, self.workflow_id, "human_review_started", timestamp_utc))
        events.append(EventLog(invoice.case_id, self.workflow_id, "human_verification", timestamp_utc, processing_duration_ms=processing_duration_ms, active_human_effort_ms=human_effort_ms, inference_cost=Decimal("0"), verification_events=1))
        events.append(EventLog(invoice.case_id, self.workflow_id, "final_disposition", timestamp_utc, final_disposition=output.decision, escalation_events=1 if output.decision == Decision.ESCALATE else 0))
        events.append(EventLog(invoice.case_id, self.workflow_id, "case_completed", timestamp_utc))
        return WorkflowRun(invoice.case_id, self.workflow_id, output, tuple(events), initial_output=output, initial_validation=validation, final_validation=validation, initial_grounding=grounding, final_grounding=grounding)


class AgentAssistedWorkflow:
    """Agent extraction followed by human verification at the same task boundary."""

    workflow_id = "agent-assisted"

    def __init__(self, executor: AgentExecutor, *, reviewer: Reviewer | None = None, policy: RetryPolicy | None = None) -> None:
        self.executor = executor
        self.reviewer = reviewer or (lambda _invoice, output: output)
        self.policy = policy or RetryPolicy()

    def process(self, invoice: InvoiceInput, *, timestamp_utc: str, human_effort_ms: Decimal = Decimal("0")) -> WorkflowRun:
        events = _base_events(invoice, self.workflow_id, timestamp_utc)
        executions: list[object] = []
        last_error: Exception | None = None
        execution: AgentExecution | None = None
        attempts_used = 0
        for attempt in range(1, self.policy.max_agent_attempts + 1):
            attempts_used = attempt
            events.append(EventLog(invoice.case_id, self.workflow_id, "model_execution_started", timestamp_utc, retry_count=max(0, attempt - 1)))
            try:
                execution = self.executor.execute(invoice, attempt=attempt)
                if execution.execution_record is not None: executions.append(execution.execution_record)
                break
            except Exception as exc:  # provider failure is converted to a controlled escalation
                last_error = exc
                execution_record = getattr(exc, "execution_record", None)
                if execution_record is not None and execution_record not in executions:
                    executions.append(execution_record)
                if attempt <= self.policy.max_retries:
                    continue
        if execution is None:
            failure_type = getattr(last_error, "failure_type", "provider_failure")
            failure_indicator = ("CLIENT_TIMEOUT" if failure_type == "timeout" else "INVALID_JSON" if failure_type == "invalid_json" else "STRUCTURED_CONTRACT_FAILURE" if failure_type in {"invalid_output", "contract_validation"} else "PROVIDER_FAILURE")
            output = WorkflowOutput(invoice.case_id, self.workflow_id, empty_field_states(invoice, "agent inference did not produce a validated value"), (), (failure_indicator,), Decision.ESCALATE, None, (), {"provider_error": str(last_error) if last_error else "unknown provider failure"}, "failed", failure_type)
            failed_record = executions[-1] if executions else None
            events.append(EventLog(
                invoice.case_id, self.workflow_id, "model_execution_failed", timestamp_utc,
                processing_duration_ms=getattr(failed_record, "client_elapsed_ms", None),
                model_execution_duration_ms=getattr(failed_record, "total_duration_ms", None),
                input_tokens=getattr(failed_record, "input_tokens", None), output_tokens=getattr(failed_record, "output_tokens", None),
                inference_cost=getattr(last_error, "inference_cost", None),
            ))
            events.append(EventLog(invoice.case_id, self.workflow_id, "failure_handled", timestamp_utc, retry_count=max(0, attempts_used - 1)))
            events.append(EventLog(invoice.case_id, self.workflow_id, "case_completed", timestamp_utc))
            return WorkflowRun(invoice.case_id, self.workflow_id, output, tuple(events), tuple(executions), initial_output=output)
        output = execution.output
        record = execution.execution_record
        from .verification import validate_workflow_output
        from .grounding import ground_workflow_output
        validation, _ = validate_workflow_output(invoice, output)
        grounding = ground_workflow_output(invoice, output)
        events.append(EventLog(invoice.case_id, self.workflow_id, "source_grounding", timestamp_utc, processing_duration_ms=grounding.duration_ms))
        events.append(EventLog(invoice.case_id, self.workflow_id, "deterministic_validation", timestamp_utc, processing_duration_ms=validation.duration_ms))
        events.append(EventLog(
            invoice.case_id, self.workflow_id, "model_execution_completed", timestamp_utc,
            processing_duration_ms=getattr(record, "client_elapsed_ms", None),
            model_execution_duration_ms=getattr(record, "total_duration_ms", None),
            input_tokens=getattr(record, "input_tokens", None), output_tokens=getattr(record, "output_tokens", None),
            inference_cost=execution.inference_cost, retry_count=max(0, attempts_used - 1),
        ))
        events.append(EventLog(invoice.case_id, self.workflow_id, "recommendation_recorded", timestamp_utc))
        return WorkflowRun(invoice.case_id, self.workflow_id, output, tuple(events), tuple(executions), initial_output=output, initial_validation=validation, final_validation=validation, initial_grounding=grounding, final_grounding=grounding)

    def review_existing(self, invoice: InvoiceInput, initial_run: WorkflowRun, reviewed_output: WorkflowOutput, *, timestamp_utc: str, human_effort_ms: Decimal = Decimal("0"), processing_duration_ms: Decimal | None = None) -> WorkflowRun:
        """Record reviewer work against an already completed agent attempt.

        The original extraction event and provider execution record are retained;
        review does not perform a second model call or create a second inference cost.
        """
        if initial_run.workflow_id != self.workflow_id or initial_run.initial_output is None:
            raise ValueError("initial run must be an agent-assisted run")
        if reviewed_output.case_id != invoice.case_id or reviewed_output.workflow_id != self.workflow_id:
            raise ValueError("reviewed output must match invoice and workflow")
        initial = initial_run.initial_output
        marked_fields = {}
        # The reviewer payload is authoritative for the final field set: omission
        # can intentionally remove a hallucinated model line item.
        for name, final_state in reviewed_output.fields.items():
            original_state = initial.fields.get(name)
            original_value = original_state.extracted if original_state is not None else None
            final_value = final_state.reviewer_modified if final_state.reviewer_modified_set else final_state.validated if final_state.validated is not None else final_state.extracted
            marked_fields[name] = FieldState(
                final_state.classification, final_state.applicability,
                extracted=original_value if original_state is not None else final_state.extracted,
                validated=final_value, unresolved=final_state.unresolved,
                reviewer_modified=(final_value if not _equivalent_value(final_value, original_value) else None), reviewer_modified_set=not _equivalent_value(final_value, original_value), reason=final_state.reason,
            )
        marked_output = WorkflowOutput(reviewed_output.case_id, reviewed_output.workflow_id, marked_fields, reviewed_output.validation_results, reviewed_output.discrepancy_indicators, reviewed_output.decision, reviewed_output.primary_escalation_reason, reviewed_output.secondary_escalation_reasons, reviewed_output.required_escalation_fields, reviewed_output.processing_status, reviewed_output.failure_type)
        from .verification import validate_workflow_output
        from .grounding import ground_workflow_output
        final_validation, _ = validate_workflow_output(invoice, marked_output)
        final_grounding = ground_workflow_output(invoice, marked_output)
        events = list(initial_run.events)
        def _field_value(state: FieldState | None) -> object:
            if state is None:
                return None
            return state.reviewer_modified if state.reviewer_modified_set else state.validated if state.validated is not None else state.extracted
        changed_fields = sum(
            1 for name in set(initial.fields) | set(reviewed_output.fields)
            if not _equivalent_value(_field_value(initial.fields.get(name)), _field_value(reviewed_output.fields.get(name)))
        )
        disposition_changed = int(marked_output.decision != initial.decision)
        validation_changed = int((marked_output.validation_results, marked_output.discrepancy_indicators) != (initial.validation_results, initial.discrepancy_indicators))
        reason_changed = int((marked_output.primary_escalation_reason, marked_output.secondary_escalation_reasons) != (initial.primary_escalation_reason, initial.secondary_escalation_reasons))
        events.append(EventLog(invoice.case_id, self.workflow_id, "human_review_started", timestamp_utc))
        events.append(EventLog(invoice.case_id, self.workflow_id, "source_grounding", timestamp_utc, processing_duration_ms=final_grounding.duration_ms))
        events.append(EventLog(invoice.case_id, self.workflow_id, "deterministic_validation", timestamp_utc, processing_duration_ms=final_validation.duration_ms))
        events.append(EventLog(invoice.case_id, self.workflow_id, "human_verification", timestamp_utc, processing_duration_ms=processing_duration_ms, active_human_effort_ms=human_effort_ms, corrections=changed_fields + validation_changed, validation_corrections=validation_changed, disposition_changes=disposition_changed, escalation_reason_changes=reason_changed, verification_events=1))
        events.append(EventLog(invoice.case_id, self.workflow_id, "final_disposition", timestamp_utc, final_disposition=marked_output.decision, escalation_events=1 if marked_output.decision == Decision.ESCALATE else 0))
        events.append(EventLog(invoice.case_id, self.workflow_id, "case_completed", timestamp_utc))
        return WorkflowRun(invoice.case_id, self.workflow_id, marked_output, tuple(events), initial_run.execution_records, initial_output=initial, reviewer_modified_output=(marked_output if marked_output != initial else None), initial_validation=initial_run.initial_validation, final_validation=final_validation, initial_grounding=initial_run.initial_grounding, final_grounding=final_grounding)
