"""Deterministic matching helpers for approved practice/evaluation metadata."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Mapping


def _band(value: Decimal, boundaries: tuple[Decimal, ...]) -> int:
    for index, boundary in enumerate(boundaries):
        if value < boundary:
            return index
    return len(boundaries)


def invoice_total_band(value: Decimal | None) -> str:
    if value is None: return "unknown"
    index = _band(value, (Decimal("1000"), Decimal("5000")))
    return ("low", "medium", "high")[index]


def line_item_count_band(count: int) -> str:
    if count < 1: return "unknown"
    return "single" if count == 1 else "few" if count <= 4 else "many"


def discrepancy_severity(amount: Decimal | None) -> str:
    if amount is None: return "unknown"
    return "none" if amount == 0 else "low" if amount <= Decimal("10") else "high"


def affected_field_band(count: int | None) -> str:
    if count is None: return "unknown"
    return "none" if count == 0 else "low" if count <= 2 else "high"


def financial_exposure_band(amount: Decimal | None) -> str:
    if amount is None: return "unknown"
    return "none" if amount == 0 else "low" if amount <= Decimal("100") else "high"


def exception_complexity(*, missing_required_fields: int = 0, missing_documentation: int = 0, ambiguous_lines: int = 0, business_conflicts: int = 0) -> str:
    """Assign the proposed complexity tier from independent exception signals."""
    count = missing_required_fields + missing_documentation + ambiguous_lines + business_conflicts
    return "none" if count == 0 else "low" if count == 1 else "medium" if count <= 3 else "high"


def matching_attributes_match(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Apply the proposed exact tiers and numeric tolerances to two metadata rows."""
    exact = ("category", "discrepancy_severity", "exception_complexity")
    if any(left.get(key) != right.get(key) for key in exact):
        return False
    if invoice_total_band(left.get("invoice_total")) != invoice_total_band(right.get("invoice_total")): return False
    if line_item_count_band(left.get("line_item_count", 0)) != line_item_count_band(right.get("line_item_count", 0)): return False
    if affected_field_band(left.get("affected_field_count")) != affected_field_band(right.get("affected_field_count")): return False
    left_exposure = left.get("financial_exposure")
    right_exposure = right.get("financial_exposure")
    if (left_exposure is None) != (right_exposure is None): return False
    if left_exposure is not None and financial_exposure_band(left_exposure) != financial_exposure_band(right_exposure): return False
    left_total = left.get("invoice_total"); right_total = right.get("invoice_total")
    if (left_total is None) != (right_total is None):
        return False
    if left_total is not None and right_total is not None:
        if left_total < 0 or right_total < 0:
            return False
        if (left_total == 0) != (right_total == 0):
            return False
        if left_total > 0 and abs(left_total - right_total) > min(left_total, right_total) * Decimal("0.10"):
            return False
    if abs(left.get("line_item_count", 0) - right.get("line_item_count", 0)) > 1: return False
    if left.get("affected_field_count") is not None and right.get("affected_field_count") is not None and abs(left["affected_field_count"] - right["affected_field_count"]) > 1: return False
    return True


def deterministic_match(left: Mapping[str, Mapping[str, Any]], right: Mapping[str, Mapping[str, Any]]) -> tuple[tuple[str, str], ...]:
    """Return a deterministic complete matching or fail without relaxing rules.

    Sorted left IDs and sorted candidate IDs define tie-breaking. Augmenting
    paths resolve conflicts so an early flexible case cannot consume the only
    eligible partner for a later case.
    """
    if len(left) != len(right):
        raise ValueError("matching populations must have equal size")
    candidates = {
        left_id: tuple(
            right_id for right_id in sorted(right)
            if matching_attributes_match(left[left_id], right[right_id])
        )
        for left_id in sorted(left)
    }
    right_owner: dict[str, str] = {}

    def augment(left_id: str, visited: set[str]) -> bool:
        for right_id in candidates[left_id]:
            if right_id in visited:
                continue
            visited.add(right_id)
            owner = right_owner.get(right_id)
            if owner is None or augment(owner, visited):
                right_owner[right_id] = left_id
                return True
        return False

    for left_id in sorted(left):
        if not augment(left_id, set()):
            raise ValueError(f"no complete valid matching exists; unmatched case: {left_id}")
    left_match = {left_id: right_id for right_id, left_id in right_owner.items()}
    if len(left_match) != len(left) or len(right_owner) != len(right):
        raise ValueError("no complete valid matching exists")
    return tuple((left_id, left_match[left_id]) for left_id in sorted(left))
