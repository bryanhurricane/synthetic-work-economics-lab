"""Authoritative practice result reconstruction and scoring service."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, Mapping

from .contracts import ReferenceAnswer, contract_from_dict, contract_to_dict
from ...economics.costs import calculate_duration_cost
from .measurement import CaseMeasurement, reconstruct_measurement
from .rules import calculate_financial_exposure, evaluate_invoice
from .scoring import ScoredCase, score_workflow_output


@dataclass(frozen=True)
class CaseResult:
    record: Any
    case_id: str
    workflow_id: str
    score: ScoredCase | None
    measurement: CaseMeasurement
    attempt_count: int | None
    failed_attempt_count: int | None
    exposure: Any | None
    terminal_status: str
    case_state: str = "completed_business_disposition"
    recovery_attempt_count: int | None = None


_MODEL_ATTEMPT_EVENTS = {"model_execution_completed", "model_execution_failed", "extraction_completed", "execution_error"}
_FAILED_MODEL_EVENTS = {"model_execution_failed", "execution_error"}


def _execution_accounting(session: Any, case_id: str, events: tuple, case_state: str) -> tuple[int | None, int | None, int | None]:
    """Count provider executions without treating case completion as inference."""
    if session.workflow_id == "manual" or session.mode == "demonstration":
        return 0, 0, 0

    attempts = session.execution_attempts.get(case_id, [])
    event_attempts = tuple(event for event in events if event.event_type in _MODEL_ATTEMPT_EVENTS)
    if attempts:
        failed = 0
        recovery = 0
        for index, attempt in enumerate(attempts):
            payload = attempt.get("payload") or {}
            output = payload.get("output") or {}
            status = str(attempt.get("status", "")).lower()
            if attempt.get("failure_reason") or status in {"failed", "invalid", "invalid_output", "timeout"} or output.get("processing_status") == "failed":
                failed += 1
            sequence = attempt.get("attempt_sequence")
            if (isinstance(sequence, int) and sequence > 1) or attempt.get("recovery_reason") or index > 0:
                recovery += 1
        return len(attempts), failed, recovery
    if event_attempts:
        count = len(event_attempts)
        failed = sum(event.event_type in _FAILED_MODEL_EVENTS for event in event_attempts)
        return count, failed, max(0, count - 1)
    if case_state == "not_started":
        return 0, 0, 0
    # A completed or active agent case with no execution record is not proof
    # that no request was made; retain the count as unknown.
    return None, None, None


def reconstruct_case_result(session: Any, record: Any, references: Mapping[str, ReferenceAnswer], invoices: Mapping[str, Any]) -> CaseResult:
    """Reconstruct one case without allowing duplicated attempt evidence."""
    current_records = record.output.get("execution_records", [])
    current_run_ids = {item.get("run_id") for item in current_records if isinstance(item, dict)}
    attempt_events: list[dict[str, Any]] = []
    attempts = session.execution_attempts.get(record.case_id, [])
    for attempt in attempts:
        attempt_records = (attempt.get("payload") or {}).get("execution_records", [])
        attempt_run_ids = {item.get("run_id") for item in attempt_records if isinstance(item, dict)}
        if current_run_ids and attempt_run_ids & current_run_ids:
            continue
        attempt_events.extend((attempt.get("payload") or {}).get("events", []))
    all_events = [*attempt_events, *record.output.get("events", [])]
    parsed_events = tuple(contract_from_dict("event_log", event) for event in all_events)
    measurement = reconstruct_measurement(parsed_events)
    raw_execution_records: list[Mapping[str, Any]] = []
    seen_run_ids: set[str] = set()
    for attempt in attempts:
        for raw in (attempt.get("payload") or {}).get("execution_records", []):
            if isinstance(raw, Mapping) and raw.get("run_id") not in seen_run_ids:
                raw_execution_records.append(raw); seen_run_ids.add(str(raw.get("run_id")))
    for raw in current_records:
        if isinstance(raw, Mapping) and raw.get("run_id") not in seen_run_ids:
            raw_execution_records.append(raw); seen_run_ids.add(str(raw.get("run_id")))
    expected_attempts = len(attempts) or measurement.attempt_count
    token_total = Decimal("0")
    token_complete = bool(raw_execution_records) and len(raw_execution_records) == expected_attempts
    local_total = Decimal("0")
    compute_rate = session.settings.get("compute_cost_per_second")
    local_complete = bool(raw_execution_records) and len(raw_execution_records) == expected_attempts and compute_rate is not None
    try:
        for raw in raw_execution_records:
            rates_present = (raw.get("pricing_input_rate_per_million") is not None and raw.get("pricing_output_rate_per_million") is not None
                             and raw.get("pricing_currency") == session.settings.get("currency", "USD"))
            if raw.get("input_tokens") is None or raw.get("output_tokens") is None or not rates_present:
                token_complete = False
            else:
                token_total += (Decimal(str(raw["input_tokens"])) * Decimal(str(raw["pricing_input_rate_per_million"])) + Decimal(str(raw["output_tokens"])) * Decimal(str(raw["pricing_output_rate_per_million"]))) / Decimal("1000000")
            if raw.get("total_duration_ms") is None or compute_rate is None:
                local_complete = False
            else:
                local_total += calculate_duration_cost(Decimal(str(raw["total_duration_ms"])), Decimal(str(compute_rate)))
    except Exception:
        token_complete = local_complete = False
    intervals = session.review_intervals.get(record.case_id, [])
    interval_elapsed_values = [Decimal(str(item["elapsed_duration_ms"])) for item in intervals if item.get("elapsed_duration_ms") is not None]
    effort_completeness = _interval_completeness(intervals, "effort_completeness")
    elapsed_completeness = _interval_completeness(intervals, "elapsed_completeness")
    interval_elapsed = sum(interval_elapsed_values, Decimal("0")) if interval_elapsed_values else None
    measurement = replace(
        measurement,
        human_review_elapsed_ms=interval_elapsed if intervals else measurement.human_review_elapsed_ms,
        # The saved review interval is not a complete case wall-clock measure.
        # Keep end-to-end elapsed time unavailable unless it was measured as such.
        end_to_end_elapsed_ms=None,
        elapsed_duration_ms=interval_elapsed if intervals else measurement.elapsed_duration_ms,
        inference_cost_basis=session.settings.get("inference_cost_basis", "unknown"),
        token_pricing_alternative=token_total if token_complete else None,
        token_pricing_alternative_complete=token_complete,
        local_compute_alternative=local_total if local_complete else None,
        local_compute_alternative_complete=local_complete,
        active_effort_completeness=effort_completeness,
        elapsed_duration_completeness=elapsed_completeness,
    )
    raw_output = record.output.get("reviewed_output", record.output.get("output", {}))
    score = None
    exposure = None
    if raw_output.get("processing_status") == "completed":
        output = contract_from_dict("workflow_output", raw_output)
        score = score_workflow_output(references[record.case_id], output, workflow_id=record.workflow_id)
        raw_source = record.output.get("source_invoice")
        source_invoice = contract_from_dict("invoice_input", raw_source) if isinstance(raw_source, Mapping) else invoices[record.case_id]
        evaluation = evaluate_invoice(source_invoice)
        exposure = calculate_financial_exposure(source_invoice, evaluation, unsafe_approval=score.outcome.value == "incorrectly_accepted")
    case_state = "terminal_technical_failure" if record.output.get("terminal_status") == "technical_failure" else "completed_business_disposition"
    attempt_count, failed_attempt_count, recovery_attempt_count = _execution_accounting(session, record.case_id, parsed_events, case_state)
    return CaseResult(
        record=record, case_id=record.case_id, workflow_id=record.workflow_id, score=score, measurement=measurement,
        attempt_count=attempt_count, failed_attempt_count=failed_attempt_count,
        exposure=exposure, terminal_status=record.output.get("terminal_status", "completed" if score else "technical_failure"),
        case_state=case_state, recovery_attempt_count=recovery_attempt_count,
    )


def _interval_completeness(intervals: list[Mapping[str, Any]], field: str) -> str:
    if not intervals:
        return "unavailable"
    values = {str(item.get(field, "unavailable")) for item in intervals}
    if "unavailable" in values:
        return "unavailable"
    if "partial" in values:
        return "partial"
    return "complete"


def reconstruct_session_results(session: Any, references: Mapping[str, ReferenceAnswer], invoices: Mapping[str, Any]) -> tuple[CaseResult, ...]:
    """Return terminal and unfinished invoice cases without inventing dispositions."""
    results = [reconstruct_case_result(session, record, references, invoices) for record in session.completed.values()]
    for case_id in session.case_ids:
        if case_id in session.completed:
            continue
        attempts = session.execution_attempts.get(case_id, [])
        intervals = session.review_intervals.get(case_id, [])
        workflow_id = session.workflow_id or "unknown"
        attempt_events = [event for attempt in attempts for event in (attempt.get("payload") or {}).get("events", [])]
        if attempt_events:
            measurement = reconstruct_measurement(tuple(contract_from_dict("event_log", event) for event in attempt_events), inference_cost_basis=session.settings.get("inference_cost_basis", "unknown"))
        else:
            measurement = CaseMeasurement(case_id, workflow_id, Decimal("0"), None, None, None, None, None, 0, 0, 0, 0, inference_cost_basis=session.settings.get("inference_cost_basis", "unknown"))
        effort_values = [Decimal(str(item.get("active_duration_ms", "0"))) for item in intervals]
        elapsed_values = [Decimal(str(item["elapsed_duration_ms"])) for item in intervals if item.get("elapsed_duration_ms") is not None]
        human_event_effort_recorded = any(
            item.get("event_type") in {"human_verification", "verification", "validation_completed", "reviewer_correction", "failure_handled"}
            and item.get("active_human_effort_ms") is not None
            for item in attempt_events
        )
        elapsed_completeness = _interval_completeness(intervals, "elapsed_completeness")
        measurement = replace(
            measurement,
            active_human_effort_ms=sum(effort_values, Decimal("0")) if intervals else measurement.active_human_effort_ms,
            human_review_elapsed_ms=sum(elapsed_values, Decimal("0")) if elapsed_values else measurement.human_review_elapsed_ms,
            end_to_end_elapsed_ms=None,
            elapsed_duration_ms=sum(elapsed_values, Decimal("0")) if elapsed_values else measurement.elapsed_duration_ms,
            inference_cost_complete=False,
            active_effort_completeness=("partial" if intervals or human_event_effort_recorded else "unavailable"),
            elapsed_duration_completeness=("unavailable" if elapsed_completeness == "unavailable" else "partial"),
        )
        last = attempts[-1] if attempts else None
        if not attempts and not intervals:
            state = "not_started"
        elif last and last.get("failure_reason"):
            state = "awaiting_recovery"
        elif last and last.get("status") == "completed":
            active_review = any("-agent-review-" in str(item.get("interval_id", "")) and item.get("status") in {"active", "paused", "interrupted"} for item in intervals)
            state = "in_progress" if active_review else "awaiting_reviewer_disposition"
        elif intervals:
            state = "in_progress"
        elif attempts:
            state = "awaiting_recovery"
        else:
            state = "in_progress"
        attempt_count, failed_attempt_count, recovery_attempt_count = _execution_accounting(session, case_id, tuple(contract_from_dict("event_log", item) for item in attempt_events), state)
        results.append(CaseResult(None, case_id, workflow_id, None, measurement, attempt_count, failed_attempt_count, None, state, state, recovery_attempt_count))
    return tuple(results)


def derived_measurement_export(session: Any, references: Mapping[str, ReferenceAnswer], invoices: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Serialize derived measurements alongside, without rewriting, raw evidence."""
    exported = []
    for result in reconstruct_session_results(session, references, invoices):
        measurement = result.measurement
        values = {}
        for name, value in vars(measurement).items():
            values[name] = str(value) if isinstance(value, Decimal) else value
        exported.append({
            "case_id": result.case_id,
            "workflow_id": result.workflow_id,
            "case_state": result.case_state,
            "terminal_status": result.terminal_status,
            "attempt_count": result.attempt_count,
            "failed_attempt_count": result.failed_attempt_count,
            "model_execution_attempt_count": result.attempt_count,
            "failed_model_attempt_count": result.failed_attempt_count,
            "recovery_attempt_count": result.recovery_attempt_count,
            "case_processing_attempted": result.record is not None or result.case_state != "not_started",
            "measurement": values,
            "financial_exposure": contract_to_dict(result.exposure) if result.exposure is not None else None,
            "financial_exposure_status": (
                "unknown" if result.exposure is None or result.exposure.potential_exposure is None
                else "confirmed_zero" if result.exposure.potential_exposure == 0
                else "known_positive"
            ),
        })
    return exported
