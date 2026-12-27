"""Deterministic, provider-independent workflow economics engine."""

from .compare import CALCULATION_VERSION, compare_workflows
from .costs import (
    calculate_duration_cost,
    calculate_agent_human_costs,
    calculate_labor_cost,
    calculate_manual_human_costs,
    calculate_token_cost,
    quantize_currency,
)
from .outcomes import cost_per_accepted_outcome, cost_per_count, summarize_outcomes
from .formatting import format_currency
from .sensitivity import (
    AcceptanceReviewSensitivity,
    SensitivityPoint,
    acceptance_review_sensitivity,
    sweep_accepted_counts,
    sweep_exception_rate,
    sweep_review_minutes,
    two_way_acceptance_review_sensitivity,
)

__all__ = [
    "CALCULATION_VERSION",
    "AcceptanceReviewSensitivity",
    "SensitivityPoint",
    "acceptance_review_sensitivity",
    "calculate_agent_human_costs",
    "calculate_duration_cost",
    "calculate_labor_cost",
    "calculate_manual_human_costs",
    "calculate_token_cost",
    "format_currency",
    "compare_workflows",
    "cost_per_accepted_outcome",
    "cost_per_count",
    "quantize_currency",
    "summarize_outcomes",
    "sweep_accepted_counts",
    "sweep_exception_rate",
    "sweep_review_minutes",
    "two_way_acceptance_review_sensitivity",
]
