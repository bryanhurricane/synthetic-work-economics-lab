"""Deterministic sensitivity sweeps over scenario assumptions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Iterable

from ..models import ModelCostProfile, OutcomeRecord, ValidationError, WorkflowScenario
from .compare import compare_workflows


@dataclass(frozen=True)
class SensitivityPoint:
    """Single point in a deterministic sensitivity sweep."""

    parameter: str
    value: Decimal | int
    manual_total_cost: Decimal
    agent_modeled_total_cost: Decimal | None
    absolute_cost_difference: Decimal | None
    percentage_difference: Decimal | None
    agent_cost_per_accepted_outcome: Decimal | None


def _point_from_comparison(parameter: str, value: Decimal | int, result) -> SensitivityPoint:
    return SensitivityPoint(
        parameter=parameter,
        value=value,
        manual_total_cost=result.manual_total_cost,
        agent_modeled_total_cost=result.agent_modeled_total_cost,
        absolute_cost_difference=result.absolute_cost_difference,
        percentage_difference=result.percentage_difference,
        agent_cost_per_accepted_outcome=result.agent_cost_per_accepted_outcome,
    )


def sweep_exception_rate(
    scenario: WorkflowScenario,
    rates: Iterable[Decimal],
    cost_profile: ModelCostProfile | None = None,
) -> list[SensitivityPoint]:
    """Evaluate how varying exception_rate changes modeled workflow economics."""
    points: list[SensitivityPoint] = []
    for rate in rates:
        varied = replace(scenario, exception_rate=rate)
        res = compare_workflows(varied, cost_profile, run_id="sweep", created_at="1970-01-01T00:00:00+00:00")
        points.append(_point_from_comparison("exception_rate", rate, res))
    return points


def sweep_review_minutes(
    scenario: WorkflowScenario,
    minutes_values: Iterable[Decimal],
    cost_profile: ModelCostProfile | None = None,
) -> list[SensitivityPoint]:
    """Evaluate how varying agent_review_minutes changes modeled workflow economics."""
    points: list[SensitivityPoint] = []
    for minutes in minutes_values:
        varied = replace(scenario, agent_review_minutes=minutes)
        res = compare_workflows(varied, cost_profile, run_id="sweep", created_at="1970-01-01T00:00:00+00:00")
        points.append(_point_from_comparison("agent_review_minutes", minutes, res))
    return points


def sweep_accepted_counts(
    scenario: WorkflowScenario,
    accepted_counts: Iterable[int],
    cost_profile: ModelCostProfile | None = None,
) -> list[SensitivityPoint]:
    """Evaluate how varying accepted outcome count changes cost per accepted outcome."""
    base = scenario.agent_outcomes or OutcomeRecord(
        generated=scenario.workload_volume,
        submitted=scenario.workload_volume,
        reviewed=scenario.workload_volume,
        accepted=scenario.workload_volume,
        accepted_established=True,
    )
    points: list[SensitivityPoint] = []
    cohort = base.reviewed if base.reviewed is not None else base.submitted if base.submitted is not None else scenario.workload_volume
    for accepted in accepted_counts:
        if isinstance(accepted, bool) or not isinstance(accepted, int) or accepted < 0 or accepted > cohort:
            raise ValidationError(f"swept accepted count must be between 0 and established cohort size {cohort}")
        rejected = cohort - accepted
        varied_outcomes = replace(base, accepted=accepted, rejected=rejected, accepted_established=True)
        varied = replace(scenario, agent_outcomes=varied_outcomes)
        res = compare_workflows(varied, cost_profile, run_id="sweep", created_at="1970-01-01T00:00:00+00:00")
        points.append(_point_from_comparison("agent_accepted_count", accepted, res))
    return points
