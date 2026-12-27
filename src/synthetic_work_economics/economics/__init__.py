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
from .sensitivity import (
    SensitivityPoint,
    sweep_accepted_counts,
    sweep_exception_rate,
    sweep_review_minutes,
)

__all__ = [
    "CALCULATION_VERSION",
    "SensitivityPoint",
    "calculate_agent_human_costs",
    "calculate_duration_cost",
    "calculate_labor_cost",
    "calculate_manual_human_costs",
    "calculate_token_cost",
    "compare_workflows",
    "cost_per_accepted_outcome",
    "cost_per_count",
    "quantize_currency",
    "summarize_outcomes",
    "sweep_accepted_counts",
    "sweep_exception_rate",
    "sweep_review_minutes",
]
