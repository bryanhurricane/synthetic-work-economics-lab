"""Pure calculation and export helpers used by the Economics Calculator UI."""

from __future__ import annotations

from dataclasses import asdict
from decimal import Decimal
from typing import Any, Mapping

from ..models import OutcomeRecord, WorkflowScenario
from .compare import compare_workflows


def published_example() -> dict[str, Any]:
    """Return the article's explicitly illustrative $40/$50/$30 example."""
    generation = Decimal("40")
    review = Decimal("50")
    rework = Decimal("30")
    generated, accepted = 100, 60
    total = generation + review + rework
    return {
        "generation_expenditure": generation,
        "human_review_expenditure": review,
        "rework_and_retry_expenditure": rework,
        "other_processing_expenditure": Decimal("0"),
        "generated_outputs": generated,
        "accepted_outcomes": accepted,
        "rejected_outputs": generated - accepted,
        "total_cost": total,
        "generation_cost_per_output": generation / Decimal(generated),
        "total_cost_per_generated_output": total / Decimal(generated),
        "accepted_outcome_cost": total / Decimal(accepted),
        "independently_verified_outcome_cost": None,
        "realized_economic_value": None,
    }


def hypothetical_export(*, mode: str, scenario_id: str, assumptions: Mapping[str, Any], outputs: Mapping[str, Any], source_session_id: str | None = None) -> dict[str, Any]:
    """Build separate analysis JSON; this function never writes session evidence."""
    def encode(value: Any) -> Any:
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, dict):
            return {str(key): encode(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [encode(item) for item in value]
        return value

    return encode({
        "schema": "swe.economics_calculator_export.v1",
        "scenario_id": scenario_id,
        "scenario_version": "1.0",
        "provenance": "evidence-derived analysis" if source_session_id else "hypothetical scenario",
        "source_session_id": source_session_id,
        "calculation_version": "0.1.0",
        "assumptions": dict(assumptions),
        "modeled_outputs": dict(outputs),
        "measurement_completeness": outputs.get("measurement_completeness", "not applicable"),
        "exclusions": ["No realized economic value or staffing effect is inferred.", "Independent verification is unavailable unless separately evidenced."],
    })


def article_scenario(*, generated: int = 100, accepted: int = 60, generation: Decimal = Decimal("40"), review: Decimal = Decimal("50"), rework: Decimal = Decimal("30"), other: Decimal = Decimal("0")) -> dict[str, Any]:
    if generated < 0 or accepted < 0 or accepted > generated:
        raise ValueError("accepted outcomes must be between zero and generated outputs")
    values = {"generation_expenditure": generation, "human_review_expenditure": review, "rework_and_retry_expenditure": rework, "other_processing_expenditure": other, "generated_outputs": generated, "accepted_outcomes": accepted, "rejected_outputs": generated - accepted}
    total = generation + review + rework + other
    values.update({"total_cost": total, "generation_cost_per_output": generation / Decimal(generated) if generated else None, "total_cost_per_generated_output": total / Decimal(generated) if generated else None, "accepted_outcome_cost": total / Decimal(accepted) if accepted else None, "independently_verified_outcome_cost": None, "realized_economic_value": None})
    return values


def hypothetical_comparison(scenario: WorkflowScenario, *, input_rate: Decimal | None, output_rate: Decimal | None):
    from ..models import ModelCostProfile, ModelIdentity
    profile = None
    if input_rate is not None and output_rate is not None:
        profile = ModelCostProfile(ModelIdentity("calculator", "hypothetical-rate"), scenario.currency, input_rate, output_rate, "user-defined", "Calculator what-if only")
    return compare_workflows(scenario, profile, run_id="calculator", created_at="1970-01-01T00:00:00+00:00")
