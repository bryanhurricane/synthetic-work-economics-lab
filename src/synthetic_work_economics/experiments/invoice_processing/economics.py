"""Batch economic summaries and three-category break-even analysis."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping

from ...economics.costs import calculate_labor_cost
from ...economics.outcomes import cost_per_accepted_outcome, cost_per_count
from ...models import OutcomeRecord, ValidationError
from .scoring import ScoredCase


@dataclass(frozen=True)
class BatchEconomicSummary:
    workflow_id: str
    total_workflow_cost: Decimal | None
    accepted_count: int
    correctly_accepted_count: int
    correctly_dispositioned_count: int
    incorrectly_accepted_count: int
    incorrectly_escalated_count: int
    accepted_outcome_cost: Decimal | None
    cost_per_correctly_accepted: Decimal | None
    cost_per_correctly_dispositioned: Decimal | None
    financial_exposure_known_total: Decimal | None
    quality_warnings: tuple[str, ...]
    financial_exposure_status: str = "unknown"
    financial_exposure_assessed_count: int = 0
    financial_exposure_population_count: int = 0
    attempted_count: int = 0
    completed_business_dispositions: int = 0
    technical_failure_count: int = 0
    known_cost_subtotal: Decimal | None = None
    cost_measurement_complete: bool = True


def summarize_batch(workflow_id: str, scored_cases: Iterable[ScoredCase], *, total_workflow_cost: Decimal | None, accepted_count: int, exposure_by_case: Mapping[str, Decimal | None] | None = None) -> BatchEconomicSummary:
    cases = tuple(scored_cases)
    if isinstance(accepted_count, bool) or not isinstance(accepted_count, int) or accepted_count < 0 or accepted_count > len(cases):
        raise ValidationError("accepted_count must be between zero and the summarized case population")
    correct_accept = sum(case.outcome.value == "correctly_accepted" for case in cases)
    correct_disposition = sum(case.outcome.value in {"correctly_accepted", "correctly_escalated"} for case in cases)
    incorrect_accept = sum(case.outcome.value == "incorrectly_accepted" for case in cases)
    incorrect_escalate = sum(case.outcome.value == "incorrectly_escalated" for case in cases)
    accepted_cost, _ = cost_per_accepted_outcome(total_workflow_cost, OutcomeRecord(accepted=accepted_count, accepted_established=True)) if total_workflow_cost is not None else (None, "unavailable")
    correct_accept_cost = cost_per_count(total_workflow_cost, correct_accept, "correctly accepted outcomes")[0]
    correct_disposition_cost = cost_per_count(total_workflow_cost, correct_disposition, "correctly dispositioned outcomes")[0]
    ids = {case.case_id for case in cases}
    supplied = dict(exposure_by_case) if exposure_by_case is not None else {}
    extra = set(supplied) - ids
    if extra:
        raise ValidationError(f"financial exposure contains cases outside summarized population: {', '.join(sorted(extra))}")
    known_exposure = [value for value in supplied.values() if value is not None]
    if any(not isinstance(value, Decimal) or value < 0 for value in known_exposure):
        raise ValidationError("financial exposure values must be non-negative Decimal amounts or None")
    assessed_count = len(known_exposure)
    exposure_total = sum(known_exposure, Decimal("0"))
    if assessed_count == 0:
        exposure_status = "unknown"
    elif assessed_count < len(cases):
        exposure_status = "partially_assessed"
    elif exposure_total == 0:
        exposure_status = "confirmed_zero"
    else:
        exposure_status = "known_positive"
    warnings = [case.quality_warning for case in cases if case.quality_warning]
    if incorrect_accept:
        warnings.append(f"Experimental quality warning: {incorrect_accept} incorrect acceptance(s) recorded.")
    return BatchEconomicSummary(
        workflow_id=workflow_id, total_workflow_cost=total_workflow_cost, accepted_count=accepted_count,
        correctly_accepted_count=correct_accept, correctly_dispositioned_count=correct_disposition,
        incorrectly_accepted_count=incorrect_accept, incorrectly_escalated_count=incorrect_escalate,
        accepted_outcome_cost=accepted_cost, cost_per_correctly_accepted=correct_accept_cost,
        cost_per_correctly_dispositioned=correct_disposition_cost,
        financial_exposure_known_total=exposure_total if assessed_count else None,
        quality_warnings=tuple(warnings), attempted_count=len(cases), completed_business_dispositions=len(cases),
        technical_failure_count=0, known_cost_subtotal=total_workflow_cost,
        cost_measurement_complete=total_workflow_cost is not None,
        financial_exposure_status=exposure_status, financial_exposure_assessed_count=assessed_count,
        financial_exposure_population_count=len(cases),
    )


def summarize_attempts(workflow_id: str, scored_cases: Iterable[ScoredCase], *, attempted_count: int, technical_failure_count: int, known_cost_subtotal: Decimal | None, total_workflow_cost: Decimal | None, accepted_count: int, exposure_by_case: Mapping[str, Decimal | None] | None = None) -> BatchEconomicSummary:
    """Summarize completed business outcomes and technical failures separately."""
    cases = tuple(scored_cases)
    base = summarize_batch(workflow_id, cases, total_workflow_cost=total_workflow_cost, accepted_count=accepted_count, exposure_by_case=exposure_by_case)
    return BatchEconomicSummary(
        workflow_id=base.workflow_id, total_workflow_cost=base.total_workflow_cost,
        accepted_count=base.accepted_count, correctly_accepted_count=base.correctly_accepted_count,
        correctly_dispositioned_count=base.correctly_dispositioned_count,
        incorrectly_accepted_count=base.incorrectly_accepted_count,
        incorrectly_escalated_count=base.incorrectly_escalated_count,
        accepted_outcome_cost=base.accepted_outcome_cost,
        cost_per_correctly_accepted=base.cost_per_correctly_accepted,
        cost_per_correctly_dispositioned=base.cost_per_correctly_dispositioned,
        financial_exposure_known_total=base.financial_exposure_known_total,
        quality_warnings=base.quality_warnings, attempted_count=attempted_count,
        completed_business_dispositions=len(cases), technical_failure_count=technical_failure_count,
        known_cost_subtotal=known_cost_subtotal, cost_measurement_complete=total_workflow_cost is not None,
        financial_exposure_status=base.financial_exposure_status,
        financial_exposure_assessed_count=base.financial_exposure_assessed_count,
        financial_exposure_population_count=base.financial_exposure_population_count,
    )


def reconstruct_session_economics(session, references, invoices) -> dict:
    """Return a read-only calculator snapshot via the authoritative Results reconstruction."""
    from .results import reconstruct_session_results

    cases = reconstruct_session_results(session, references, invoices)
    measurements = [case.measurement for case in cases]
    workflow = session.workflow_id or "unknown"
    accepted = sum(bool(case.record and case.record.decision == "Accept") for case in cases)
    scores = [case.score for case in cases if case.score is not None]
    exposures = [case.exposure.potential_exposure for case in cases if case.exposure is not None]
    attempt_counts = [case.attempt_count for case in cases]
    failed_attempt_counts = [case.failed_attempt_count for case in cases]
    recovery_attempt_counts = [case.recovery_attempt_count for case in cases]
    attempt_count = sum(attempt_counts) if all(value is not None for value in attempt_counts) else None
    failed_attempts = sum(failed_attempt_counts) if all(value is not None for value in failed_attempt_counts) else None
    recovery_attempts = sum(recovery_attempt_counts) if all(value is not None for value in recovery_attempt_counts) else None
    input_values = [item.input_tokens for item in measurements if item.input_tokens is not None]
    output_values = [item.output_tokens for item in measurements if item.output_tokens is not None]
    provider_values = [item.model_execution_duration_ms for item in measurements if item.model_execution_duration_ms is not None]
    client_values = [item.client_elapsed_ms for item in measurements if item.client_elapsed_ms is not None]
    labor_raw = session.settings.get("hourly_labor_rate")
    hourly = Decimal(str(labor_raw)) if labor_raw is not None else None
    known_labor = sum((calculate_labor_cost(item.active_human_effort_ms / Decimal("60000"), hourly) for item in measurements if hourly is not None and item.active_effort_completeness != "unavailable"), Decimal("0"))
    labor_complete = hourly is not None and all(item.active_effort_completeness == "complete" for item in measurements)
    prerecorded = session.mode == "demonstration"
    if workflow == "manual" or prerecorded:
        inference_known = Decimal("0")
        inference_complete = True
    else:
        inference_values = [item.inference_cost for item in measurements]
        inference_known = sum((value for value in inference_values if value is not None), Decimal("0"))
        inference_complete = bool(inference_values) and all(value is not None and item.inference_cost_complete for item, value in zip(measurements, inference_values))
    known_subtotal = known_labor + inference_known
    expenditure_terminal = all(
        case.case_state == "terminal_technical_failure"
        or (case.case_state == "completed_business_disposition" and case.score is not None)
        for case in cases
    )
    cost_complete = bool(measurements) and expenditure_terminal and labor_complete and inference_complete
    total_cost = known_subtotal if cost_complete else None
    correct_accept = sum(case.outcome.value == "correctly_accepted" for case in scores)
    correct_disposition = sum(case.outcome.value in {"correctly_accepted", "correctly_escalated"} for case in scores)
    return {
        "session_id": session.session_id, "workflow_id": workflow, "case_count": len(cases),
        "cases_attempted": sum(case.record is not None or case.case_state != "not_started" for case in cases),
        "attempt_count": attempt_count, "failed_attempt_count": failed_attempts,
        "model_execution_attempts": attempt_count, "failed_model_attempts": failed_attempts,
        "recovery_attempt_count": recovery_attempts,
        "prerecorded_output_count": sum(session.mode == "demonstration" and case.record is not None for case in cases),
        "completed_dispositions": sum(case.score is not None for case in cases),
        "technical_failure_count": sum(case.case_state == "terminal_technical_failure" for case in cases),
        "accepted_count": accepted, "correctly_accepted_count": correct_accept,
        "correctly_dispositioned_count": correct_disposition,
        "incorrectly_accepted_count": sum(case.outcome.value == "incorrectly_accepted" for case in scores),
        "input_tokens": sum(input_values) if input_values and all(item.token_measurement_complete for item in measurements) else None,
        "output_tokens": sum(output_values) if output_values and all(item.token_measurement_complete for item in measurements) else None,
        "provider_duration_ms": sum(provider_values, Decimal("0")) if provider_values and all(item.provider_duration_complete for item in measurements) else None,
        "client_latency_ms": sum(client_values, Decimal("0")) if client_values and all(item.client_duration_complete for item in measurements) else None,
        "active_human_effort_ms": sum((item.active_human_effort_ms for item in measurements), Decimal("0")),
        "corrections": sum(item.corrections for item in measurements),
        "verification_events": sum(item.verification_events for item in measurements),
        "escalation_events": sum(item.escalation_events for item in measurements),
        "active_effort_complete": all(item.active_effort_completeness == "complete" for item in measurements),
        "review_elapsed_ms": sum((item.human_review_elapsed_ms for item in measurements if item.human_review_elapsed_ms is not None), Decimal("0")) if measurements and all(item.human_review_elapsed_ms is not None for item in measurements) else None,
        "known_labor_cost": known_labor if hourly is not None else None,
        "known_inference_cost": inference_known if workflow == "manual" or prerecorded or any(item.inference_cost is not None for item in measurements) else None,
        "known_cost_subtotal": known_subtotal,
        "total_workflow_cost": total_cost, "cost_complete": cost_complete,
        "cost_per_accepted": cost_per_count(total_cost, accepted, "accepted invoices")[0],
        "cost_per_correctly_accepted": cost_per_count(total_cost, correct_accept, "correctly accepted invoices")[0],
        "cost_per_correctly_dispositioned": cost_per_count(total_cost, correct_disposition, "correctly dispositioned invoices")[0],
        "financial_exposure_known_total": sum((value for value in exposures if value is not None), Decimal("0")) if any(value is not None for value in exposures) else None,
        "financial_exposure_status": "unknown" if not exposures or not any(value is not None for value in exposures) else "partially_assessed" if len(exposures) < len(cases) or any(value is None for value in exposures) else "confirmed_zero" if sum(exposures, Decimal("0")) == 0 else "known_positive",
        "measurements": measurements, "cases": cases,
        "execution_attempts": [attempt for case_id in session.case_ids for attempt in session.execution_attempts.get(case_id, [])],
        "measurement_completeness": {"tokens": all(item.token_measurement_complete for item in measurements), "provider_duration": all(item.provider_duration_complete for item in measurements), "client_latency": all(item.client_duration_complete for item in measurements), "human_effort": all(item.active_effort_completeness == "complete" for item in measurements), "inference_cost": inference_complete, "labor_cost": labor_complete, "model_execution_attempts": attempt_count is not None},
    }


@dataclass(frozen=True)
class BreakEvenAnalysis:
    category_differences: Mapping[str, Decimal]
    workload_proportions: Mapping[str, Decimal]
    expected_difference: Decimal
    interior_break_even: bool
    note: str


def three_category_break_even(manual_costs: Mapping[str, Decimal], agent_costs: Mapping[str, Decimal], workload_proportions: Mapping[str, Decimal]) -> BreakEvenAnalysis:
    categories = ("routine", "discrepancy_signals", "exception")
    if set(manual_costs) != set(categories) or set(agent_costs) != set(categories) or set(workload_proportions) != set(categories):
        raise ValueError("three-category analysis requires routine, discrepancy_signals, and exception")
    if sum(workload_proportions.values(), Decimal("0")) != Decimal("1"):
        raise ValueError("workload proportions must sum to 1")
    deltas = {category: manual_costs[category] - agent_costs[category] for category in categories}
    expected = sum((workload_proportions[category] * deltas[category] for category in categories), Decimal("0"))
    interior = min(deltas.values()) < 0 < max(deltas.values())
    return BreakEvenAnalysis(deltas, dict(workload_proportions), expected, interior, "Positive difference means agent-assisted lower expected cost; this is illustrative workload-mix analysis, not observed performance.")
