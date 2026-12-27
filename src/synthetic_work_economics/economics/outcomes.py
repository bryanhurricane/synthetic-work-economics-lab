"""Outcome accounting and cost-per-accepted-outcome calculations."""

from __future__ import annotations

from decimal import Decimal

from ..models import OutcomeRecord


def cost_per_count(total_cost: Decimal | None, outcome_count: int, outcome_label: str) -> tuple[Decimal | None, str | None]:
    """Compute a cost ratio for an explicit non-negative outcome count."""
    if total_cost is None:
        return None, "total modeled cost is unavailable"
    if isinstance(outcome_count, bool) or not isinstance(outcome_count, int) or outcome_count < 0:
        raise ValueError("outcome_count must be a non-negative integer")
    if outcome_count == 0:
        return None, f"zero {outcome_label}; cost ratio is undefined"
    return total_cost / Decimal(outcome_count), None


def cost_per_accepted_outcome(
    total_cost: Decimal | None,
    outcomes: OutcomeRecord | None,
) -> tuple[Decimal | None, str | None]:
    """Compute cost per accepted outcome strictly from established accepted counts.

    Never uses `generated`, `submitted`, or `reviewed` counts as a substitute
    denominator for `accepted`.
    """
    if total_cost is None:
        return None, "total modeled cost is unavailable"
    if outcomes is None or not outcomes.accepted_established:
        return None, "accepted outcomes are not established by the scenario"
    if outcomes.accepted_established and any(
        population is not None and outcomes.accepted > population
        for population in (outcomes.generated, outcomes.submitted, outcomes.reviewed)
    ):
        return None, "accepted outcomes exceed an established generated/submitted/reviewed population"
    if outcomes.rejected is not None and outcomes.accepted_established and any(
        population is not None and outcomes.accepted + outcomes.rejected > population
        for population in (outcomes.generated, outcomes.submitted, outcomes.reviewed)
    ):
        return None, "accepted and rejected outcomes exceed an established generated/submitted/reviewed population"
    return cost_per_count(total_cost, outcomes.accepted, "accepted outcomes")


def summarize_outcomes(outcomes: OutcomeRecord) -> dict[str, int | None | bool]:
    """Return an explicit dictionary preserving all distinct outcome stages."""
    return {
        "generated": outcomes.generated,
        "submitted": outcomes.submitted,
        "reviewed": outcomes.reviewed,
        "accepted": outcomes.accepted,
        "rejected": outcomes.rejected,
        "corrected": outcomes.corrected,
        "reworked": outcomes.reworked,
        "accepted_established": outcomes.accepted_established,
        "accepted_basis": outcomes.accepted_basis,
    }
