"""Deterministic manual-baseline vs. agent-assisted workflow comparisons."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Sequence

from ..models import (
    ComparisonResult,
    CostDriver,
    ModelCostProfile,
    OutcomeRecord,
    WorkflowScenario,
)
from ..providers.base import ExecutionRecord
from .costs import (
    calculate_agent_human_costs,
    calculate_manual_human_costs,
    calculate_token_cost,
)
from .outcomes import cost_per_accepted_outcome

CALCULATION_VERSION = "0.1.0"
PERCENT_SCALE = Decimal("100")


def _build_cost_drivers(
    manual_human: Decimal,
    agent_human: Decimal,
    manual_processing: Decimal,
    agent_review: Decimal,
    agent_exception: Decimal,
    agent_correction: Decimal,
    agent_rework: Decimal,
    platform_allocation: Decimal,
    generation_cost: Decimal | None,
    generation_source: str,
) -> tuple[CostDriver, ...]:
    drivers = [
        CostDriver(
            code="human_processing_to_review",
            description="Shift from manual processing to agent-assisted human review",
            manual_amount=manual_processing,
            agent_amount=agent_review,
            delta_amount=agent_review - manual_processing,
        ),
        CostDriver(
            code="exception_handling",
            description="Agent-assisted exception handling labor",
            manual_amount=Decimal("0"),
            agent_amount=agent_exception,
            delta_amount=agent_exception,
        ),
    ]
    if agent_correction > Decimal("0"):
        drivers.append(
            CostDriver(
                code="correction_labor",
                description="Separate human correction labor",
                manual_amount=Decimal("0"),
                agent_amount=agent_correction,
                delta_amount=agent_correction,
            )
        )
    if agent_rework > Decimal("0"):
        drivers.append(
            CostDriver(
                code="rework_labor",
                description="Separate human rework labor",
                manual_amount=Decimal("0"),
                agent_amount=agent_rework,
                delta_amount=agent_rework,
            )
        )
    if platform_allocation > Decimal("0"):
        drivers.append(
            CostDriver(
                code="platform_allocation",
                description="Fixed platform or workload allocation",
                manual_amount=Decimal("0"),
                agent_amount=platform_allocation,
                delta_amount=platform_allocation,
            )
        )
    if generation_cost is not None:
        drivers.append(
            CostDriver(
                code="generation_expenditure",
                description=generation_source,
                manual_amount=Decimal("0"),
                agent_amount=generation_cost,
                delta_amount=generation_cost,
            )
        )
    return tuple(drivers)


def _summarize_measured_inference(
    execution_records: Sequence[ExecutionRecord] | None,
    cost_profile: ModelCostProfile | None,
    expected_currency: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    if not execution_records:
        return None, ["measured_inference unavailable: no execution records supplied"]

    completed = [rec for rec in execution_records if rec.status == "completed"]
    non_completed = [rec for rec in execution_records if rec.status != "completed"]

    in_vals = [rec.input_tokens for rec in completed if rec.input_tokens is not None]
    out_vals = [rec.output_tokens for rec in completed if rec.output_tokens is not None]
    measured_in = sum(in_vals) if completed and len(in_vals) == len(completed) else None
    measured_out = sum(out_vals) if completed and len(out_vals) == len(completed) else None

    def _sum_ms(attr: str) -> Decimal | None:
        vals = [getattr(rec, attr) for rec in completed if getattr(rec, attr) is not None]
        return sum(vals, Decimal("0")) if vals else None

    measured_token_cost: Decimal | None = None
    measured_token_cost_reason: str | None = None
    if measured_in is not None and measured_out is not None:
        _, _, measured_token_cost, measured_token_cost_reason = calculate_token_cost(
            measured_in,
            measured_out,
            cost_profile,
            expected_currency,
        )
    else:
        measured_token_cost_reason = "measured_token_cost unavailable: incomplete native token counts"

    notes: list[str] = []
    if non_completed:
        notes.append(f"measured_inference includes {len(non_completed)} non-completed execution record(s)")
    if measured_token_cost_reason is not None:
        notes.append(measured_token_cost_reason)

    summary: dict[str, Any] = {
        "record_count": len(execution_records),
        "completed_count": len(completed),
        "non_completed_count": len(non_completed),
        "provider_ids": sorted({rec.provider_id for rec in execution_records}),
        "provider_model_ids": sorted({rec.provider_model_id for rec in execution_records}),
        "measured_input_tokens": measured_in,
        "measured_output_tokens": measured_out,
        "measured_token_cost": measured_token_cost,
        "prompt_eval_duration_ms": _sum_ms("prompt_eval_duration_ms"),
        "generation_duration_ms": _sum_ms("generation_duration_ms"),
        "total_duration_ms": _sum_ms("total_duration_ms"),
        "load_duration_ms": _sum_ms("load_duration_ms"),
    }
    return summary, notes


def compare_workflows(
    scenario: WorkflowScenario,
    cost_profile: ModelCostProfile | None = None,
    *,
    execution_records: Sequence[ExecutionRecord] | None = None,
    run_id: str | None = None,
    created_at: str | None = None,
) -> ComparisonResult:
    """Compare manual baseline and agent-assisted economics deterministically."""
    resolved_run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
    resolved_created_at = created_at or datetime.now(timezone.utc).isoformat()

    total_input_tokens = scenario.workload_volume * scenario.input_tokens_per_item
    total_output_tokens = scenario.workload_volume * scenario.output_tokens_per_item

    input_cost, output_cost, token_cost, token_unavailable = calculate_token_cost(
        total_input_tokens,
        total_output_tokens,
        cost_profile,
        scenario.currency,
    )

    manual_human = calculate_manual_human_costs(scenario)
    agent_human = calculate_agent_human_costs(scenario)

    manual_total = manual_human.total
    agent_non_token = agent_human.total + scenario.platform_allocation
    generation_cost = scenario.generation_expenditure if scenario.generation_expenditure is not None else token_cost
    agent_total = agent_non_token + generation_cost if generation_cost is not None else None

    if agent_total is not None:
        # Positive = modeled savings; negative = agent-assisted workflow is more expensive.
        absolute_diff: Decimal | None = manual_total - agent_total
        if manual_total > Decimal("0"):
            percentage_diff: Decimal | None = (absolute_diff / manual_total) * PERCENT_SCALE
        else:
            percentage_diff = None
    else:
        absolute_diff = None
        percentage_diff = None

    manual_outcomes = scenario.manual_outcomes or OutcomeRecord(
        submitted=scenario.workload_volume,
        reviewed=scenario.workload_volume,
        accepted_established=False,
    )
    agent_outcomes = scenario.agent_outcomes or OutcomeRecord(
        generated=scenario.workload_volume,
        submitted=scenario.workload_volume,
        accepted_established=False,
    )

    manual_cpa, manual_cpa_reason = cost_per_accepted_outcome(manual_total, manual_outcomes)
    agent_cpa, agent_cpa_reason = cost_per_accepted_outcome(agent_total, agent_outcomes)
    measured_summary, measured_notes = _summarize_measured_inference(
        execution_records,
        cost_profile,
        scenario.currency,
    )

    unavailable: list[str] = []
    if token_unavailable is not None:
        unavailable.append(token_unavailable)
    if manual_cpa_reason is not None:
        unavailable.append(f"manual cost_per_accepted_outcome unavailable: {manual_cpa_reason}")
    if agent_cpa_reason is not None:
        unavailable.append(f"agent cost_per_accepted_outcome unavailable: {agent_cpa_reason}")
    unavailable.extend(measured_notes)

    assumptions = [
        f"Workload volume: {scenario.workload_volume} items",
        f"Assumed tokens per item: {scenario.input_tokens_per_item} input, {scenario.output_tokens_per_item} output",
        f"Hourly human labor rate: {scenario.hourly_labor_rate} {scenario.currency}/hour",
        f"Manual processing time: {scenario.manual_processing_minutes} min/item",
        f"Agent-assisted review time: {scenario.agent_review_minutes} min/item",
        f"Exception rate: {scenario.exception_rate * PERCENT_SCALE}% at {scenario.exception_handling_minutes} min/exception",
    ]
    if scenario.platform_allocation > Decimal("0"):
        assumptions.append(f"Fixed platform allocation: {scenario.platform_allocation} {scenario.currency}")
    if cost_profile is not None and cost_profile.has_configured_rates:
        assumptions.append(
            f"Configured token rates ({cost_profile.rate_source}, profile v{cost_profile.profile_version}): "
            f"{cost_profile.input_rate_per_million_tokens}/1M input, "
            f"{cost_profile.output_rate_per_million_tokens}/1M output {cost_profile.currency}"
        )

    limitations = [
        "Theoretical token estimates are derived from scenario assumptions, not measured local inference.",
        "Configured token rates do not represent actual local electricity, hardware depreciation, or operating costs.",
        "Partial workflow cost model: excluded categories are not included in modeled totals.",
        "Cost per independently verified accepted outcome is unavailable: general outcome records do not contain independent verification evidence.",
    ]
    cost_shifting_warnings: list[str] = []
    if agent_outcomes.accepted_established and agent_outcomes.accepted > 0 and scenario.agent_review_minutes == 0:
        cost_shifting_warnings.append("Positive accepted outcomes are paired with zero agent review time; equivalent verification or assurance is not established.")
    if agent_outcomes.accepted_established and agent_outcomes.accepted > 0 and scenario.exception_rate == 0:
        cost_shifting_warnings.append("Positive accepted outcomes are paired with zero exception-handling allowance; confirm this does not omit real exception work.")

    drivers = _build_cost_drivers(
        manual_human=manual_human.total,
        agent_human=agent_human.total,
        manual_processing=manual_human.manual_processing,
        agent_review=agent_human.review,
        agent_exception=agent_human.exception_handling,
        agent_correction=agent_human.correction,
        agent_rework=agent_human.rework,
        platform_allocation=scenario.platform_allocation,
        generation_cost=generation_cost,
        generation_source=("Configured generation/local compute allocation" if scenario.generation_expenditure is not None else "Theoretical model token cost from configured rates"),
    )

    return ComparisonResult(
        run_id=resolved_run_id,
        created_at=resolved_created_at,
        calculation_version=CALCULATION_VERSION,
        scenario_id=scenario.scenario_id,
        scenario_version=scenario.scenario_version,
        currency=scenario.currency,
        model_identity=cost_profile.model_identity if cost_profile is not None else None,
        model_cost_profile_version=cost_profile.profile_version if cost_profile is not None else None,
        total_input_tokens=total_input_tokens,
        total_output_tokens=total_output_tokens,
        theoretical_input_cost=input_cost,
        theoretical_output_cost=output_cost,
        theoretical_token_cost=token_cost,
        measured_inference=measured_summary,
        manual_human_costs=manual_human,
        agent_human_costs=agent_human,
        human_workflow_cost_manual=manual_human.total,
        human_workflow_cost_agent=agent_human.total,
        platform_allocation=scenario.platform_allocation,
        manual_total_cost=manual_total,
        agent_non_token_cost=agent_non_token,
        agent_modeled_total_cost=agent_total,
        absolute_cost_difference=absolute_diff,
        percentage_difference=percentage_diff,
        manual_outcomes=manual_outcomes,
        agent_outcomes=agent_outcomes,
        manual_cost_per_accepted_outcome=manual_cpa,
        agent_cost_per_accepted_outcome=agent_cpa,
        cost_drivers=drivers,
        included_categories=scenario.included_categories,
        excluded_categories=scenario.excluded_categories,
        assumptions=tuple(assumptions),
        limitations=tuple(limitations),
        unavailable_measurements=tuple(unavailable),
        generation_expenditure=generation_cost,
        cost_shifting_warnings=tuple(cost_shifting_warnings),
        independently_verified_accepted_count=None,
        cost_per_independently_verified_accepted=None,
    )
