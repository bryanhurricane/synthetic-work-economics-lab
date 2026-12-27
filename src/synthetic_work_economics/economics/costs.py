"""Deterministic decimal-safe cost calculations (provider-independent)."""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from ..models import (
    HumanCostBreakdown,
    ModelCostProfile,
    ValidationError,
    WorkflowScenario,
)

TOKENS_PER_MILLION = Decimal("1000000")
MINUTES_PER_HOUR = Decimal("60")


def quantize_currency(amount: Decimal, quantum: str = "0.01") -> Decimal:
    """Round a Decimal currency amount at the reporting boundary."""
    return amount.quantize(Decimal(quantum), rounding=ROUND_HALF_UP)


def calculate_labor_cost(minutes: Decimal, hourly_rate: Decimal) -> Decimal:
    """Compute labor cost from minutes and hourly rate using exact Decimal division."""
    if minutes < Decimal("0"):
        raise ValidationError(f"minutes must be >= 0, got {minutes}")
    if hourly_rate < Decimal("0"):
        raise ValidationError(f"hourly_rate must be >= 0, got {hourly_rate}")
    return (minutes / MINUTES_PER_HOUR) * hourly_rate


def calculate_duration_cost(duration_ms: Decimal, rate_per_second: Decimal) -> Decimal:
    """Allocate a configured per-second compute rate to measured milliseconds."""
    if duration_ms < Decimal("0"):
        raise ValidationError("duration_ms must be >= 0")
    if rate_per_second < Decimal("0"):
        raise ValidationError("rate_per_second must be >= 0")
    return (duration_ms / Decimal("1000")) * rate_per_second


def calculate_token_cost(
    input_tokens: int,
    output_tokens: int,
    cost_profile: ModelCostProfile | None,
    expected_currency: str,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, str | None]:
    """Compute theoretical input, output, and total token cost.

    Returns (None, None, None, reason) when rates are missing/unconfigured.
    Never fabricates or silently populates token prices.
    """
    if input_tokens < 0 or output_tokens < 0:
        raise ValidationError("token counts must be >= 0")
    if cost_profile is None:
        return None, None, None, "theoretical_token_cost unavailable: no model cost profile provided"
    if cost_profile.currency != expected_currency:
        raise ValidationError(
            f"Currency mismatch: scenario uses {expected_currency!r} but cost profile uses {cost_profile.currency!r}"
        )
    if not cost_profile.has_configured_rates:
        return (
            None,
            None,
            None,
            "theoretical_token_cost unavailable: model input/output token rates are not configured",
        )

    assert cost_profile.input_rate_per_million_tokens is not None
    assert cost_profile.output_rate_per_million_tokens is not None

    input_cost = (Decimal(input_tokens) / TOKENS_PER_MILLION) * cost_profile.input_rate_per_million_tokens
    output_cost = (Decimal(output_tokens) / TOKENS_PER_MILLION) * cost_profile.output_rate_per_million_tokens
    return input_cost, output_cost, input_cost + output_cost, None


def calculate_manual_human_costs(scenario: WorkflowScenario) -> HumanCostBreakdown:
    """Compute human labor costs for the manual baseline workflow."""
    volume = Decimal(scenario.workload_volume)
    manual_minutes = volume * scenario.manual_processing_minutes
    return HumanCostBreakdown(
        manual_processing=calculate_labor_cost(manual_minutes, scenario.hourly_labor_rate),
    )


def calculate_agent_human_costs(scenario: WorkflowScenario) -> HumanCostBreakdown:
    """Compute human labor costs for the agent-assisted workflow without double-counting."""
    volume = Decimal(scenario.workload_volume)
    review_minutes = volume * scenario.agent_review_minutes
    exception_minutes = volume * scenario.exception_rate * scenario.exception_handling_minutes
    correction_minutes = volume * scenario.correction_rate * scenario.correction_minutes
    rework_minutes = volume * scenario.rework_rate * scenario.rework_minutes

    return HumanCostBreakdown(
        review=calculate_labor_cost(review_minutes, scenario.hourly_labor_rate),
        exception_handling=calculate_labor_cost(exception_minutes, scenario.hourly_labor_rate),
        correction=calculate_labor_cost(correction_minutes, scenario.hourly_labor_rate),
        rework=calculate_labor_cost(rework_minutes, scenario.hourly_labor_rate),
    )
