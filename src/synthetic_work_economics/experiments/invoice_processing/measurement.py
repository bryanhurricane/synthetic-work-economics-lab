"""Event reconstruction and practice-case economic measurement."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from ...economics.costs import calculate_labor_cost
from ...economics.costs import calculate_token_cost
from ...models import ValidationError
from ...models import ModelCostProfile
from ...providers.base import ExecutionRecord
from .contracts import EventLog

INFERENCE_COST_BASIS_UNKNOWN = "unknown"
INFERENCE_COST_BASIS_TOKEN_PRICING = "illustrative_token_pricing"
INFERENCE_COST_BASIS_LOCAL_COMPUTE = "local_compute_allocation"
INFERENCE_COST_BASES = {INFERENCE_COST_BASIS_UNKNOWN, INFERENCE_COST_BASIS_TOKEN_PRICING, INFERENCE_COST_BASIS_LOCAL_COMPUTE}


@dataclass(frozen=True)
class CaseMeasurement:
    case_id: str
    workflow_id: str
    active_human_effort_ms: Decimal
    elapsed_duration_ms: Decimal | None
    model_execution_duration_ms: Decimal | None
    input_tokens: int | None
    output_tokens: int | None
    inference_cost: Decimal | None
    retries: int
    corrections: int
    verification_events: int
    escalation_events: int
    client_elapsed_ms: Decimal | None = None
    input_tokens_measured: bool = False
    output_tokens_measured: bool = False
    provider_duration_measured: bool = False
    human_review_elapsed_ms: Decimal | None = None
    end_to_end_elapsed_ms: Decimal | None = None
    attempt_count: int = 0
    measured_attempt_count: int = 0
    token_measurement_complete: bool = True
    provider_duration_complete: bool = True
    client_duration_complete: bool = True
    inference_cost_complete: bool = True
    inference_cost_basis: str = INFERENCE_COST_BASIS_UNKNOWN
    token_pricing_alternative: Decimal | None = None
    token_pricing_alternative_complete: bool = False
    local_compute_alternative: Decimal | None = None
    local_compute_alternative_complete: bool = False
    active_effort_completeness: str = "complete"
    elapsed_duration_completeness: str = "complete"


@dataclass(frozen=True)
class LocalComputeCostAssumptions:
    currency: str = "USD"
    cost_per_second: Decimal | None = None
    notes: str = ""


def inference_cost_from_record(record: ExecutionRecord, assumptions: LocalComputeCostAssumptions | None, profile: ModelCostProfile | None, expected_currency: str, basis: str = INFERENCE_COST_BASIS_UNKNOWN) -> Decimal | None:
    if basis not in INFERENCE_COST_BASES:
        raise ValidationError(f"unknown inference costing basis: {basis}")
    if basis == INFERENCE_COST_BASIS_TOKEN_PRICING and profile is not None and profile.input_rate_per_million_tokens is not None and profile.output_rate_per_million_tokens is not None and record.input_tokens is not None and record.output_tokens is not None:
        _, _, total, _ = calculate_token_cost(record.input_tokens, record.output_tokens, profile, expected_currency)
        if total is not None: return total
    if basis == INFERENCE_COST_BASIS_LOCAL_COMPUTE and assumptions is not None and assumptions.cost_per_second is not None and record.total_duration_ms is not None:
        if assumptions.currency != expected_currency: raise ValidationError("compute-cost currency does not match invoice currency")
        return (record.total_duration_ms / Decimal("1000")) * assumptions.cost_per_second
    return None


def reconstruct_measurement(events: Iterable[EventLog], *, inference_cost_basis: str = INFERENCE_COST_BASIS_UNKNOWN) -> CaseMeasurement:
    # A completed case may contain the same attempt event in both its
    # append-only attempt record and its final decision record. Exact event
    # duplicates are evidence duplication, not additional work.
    events = tuple(dict.fromkeys(events))
    if not events:
        raise ValidationError("at least one event is required")
    case_ids = {event.case_id for event in events}; workflow_ids = {event.workflow_id for event in events}
    if len(case_ids) != 1 or len(workflow_ids) != 1:
        raise ValidationError("events must belong to one case and workflow")
    human = sum((event.active_human_effort_ms or Decimal("0") for event in events), Decimal("0"))
    elapsed_values = [event.processing_duration_ms for event in events if event.processing_duration_ms is not None and event.event_type not in {"deterministic_validation", "source_grounding"}]
    client_values = [event.processing_duration_ms for event in events if event.event_type in {"model_execution_completed", "model_execution_failed", "extraction_completed"} and event.processing_duration_ms is not None]
    review_values = [event.processing_duration_ms for event in events if event.event_type in {"human_verification", "verification", "validation_completed"} and event.processing_duration_ms is not None]
    model_values = [event.model_execution_duration_ms for event in events if event.model_execution_duration_ms is not None]
    input_values = [event.input_tokens for event in events if event.input_tokens is not None]
    output_values = [event.output_tokens for event in events if event.output_tokens is not None]
    costs = [event.inference_cost for event in events if event.inference_cost is not None]
    terminal_events = tuple(event for event in events if event.event_type in {"model_execution_completed", "model_execution_failed", "extraction_completed", "execution_error"})
    attempt_count = len(terminal_events)
    measured_attempt_count = sum(
        event.input_tokens is not None and event.output_tokens is not None and event.model_execution_duration_ms is not None and event.processing_duration_ms is not None and event.inference_cost is not None
        for event in terminal_events
    )
    token_complete = all(event.input_tokens is not None and event.output_tokens is not None for event in terminal_events)
    provider_complete = all(event.model_execution_duration_ms is not None for event in terminal_events)
    client_complete = all(event.processing_duration_ms is not None for event in terminal_events)
    cost_complete = all(event.inference_cost is not None for event in terminal_events)
    return CaseMeasurement(
        case_id=events[0].case_id, workflow_id=events[0].workflow_id,
        active_human_effort_ms=human, elapsed_duration_ms=sum(elapsed_values, Decimal("0")) if elapsed_values else None, model_execution_duration_ms=sum(model_values, Decimal("0")) if model_values else None,
        input_tokens=sum(input_values) if input_values else None, output_tokens=sum(output_values) if output_values else None,
        inference_cost=sum(costs, Decimal("0")) if costs else None,
        retries=sum(event.retry_count for event in events), corrections=sum(event.corrections for event in events),
        verification_events=sum(event.verification_events for event in events), escalation_events=sum(event.escalation_events for event in events),
        client_elapsed_ms=sum(client_values, Decimal("0")) if client_values else None,
        input_tokens_measured=bool(input_values), output_tokens_measured=bool(output_values), provider_duration_measured=bool(model_values),
        human_review_elapsed_ms=sum(review_values, Decimal("0")) if review_values else None,
        # Event durations are phase measurements and may overlap; they are not
        # a measured case-level wall-clock interval.
        end_to_end_elapsed_ms=None,
        attempt_count=attempt_count, measured_attempt_count=measured_attempt_count,
        token_measurement_complete=token_complete, provider_duration_complete=provider_complete,
        client_duration_complete=client_complete, inference_cost_complete=cost_complete,
        inference_cost_basis=inference_cost_basis,
    )


def workflow_cost(measurement: CaseMeasurement, hourly_labor_rate: Decimal) -> Decimal | None:
    """Use existing labor-cost arithmetic; preserve unavailable inference cost."""
    human = calculate_labor_cost(measurement.active_human_effort_ms / Decimal("60000"), hourly_labor_rate)
    if measurement.active_effort_completeness != "complete" or measurement.inference_cost is None or not measurement.inference_cost_complete:
        return None
    return human + measurement.inference_cost
