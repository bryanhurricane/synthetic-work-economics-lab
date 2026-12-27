from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from synthetic_work_economics.economics.sensitivity import (
    acceptance_review_sensitivity,
    two_way_acceptance_review_sensitivity,
)
from synthetic_work_economics.models import ValidationError


def test_standalone_baseline_is_120_dollars_for_60_accepted_outcomes():
    result = acceptance_review_sensitivity(
        generated_outputs=100, fixed_non_review_expenditure=Decimal("80"),
        acceptance_rate=Decimal("0.60"), human_review_expenditure=Decimal("40"),
    )
    assert result.accepted_outcomes == 60
    assert result.total_cost == Decimal("120")
    assert result.cost_per_accepted_outcome == Decimal("2")


def test_two_way_matrix_varies_both_axes_and_uses_usd_cost_per_acceptance():
    matrix = two_way_acceptance_review_sensitivity(
        generated_outputs=100, fixed_non_review_expenditure=Decimal("80"),
        acceptance_rates=(Decimal("0.2"), Decimal("0.6"), Decimal("1")),
        human_review_expenditures=(Decimal("0"), Decimal("40")),
    )
    assert len(matrix) == 2
    assert [cell.cost_per_accepted_outcome for cell in matrix[0]] == [Decimal("4"), Decimal("1.333333333333333333333333333"), Decimal("0.8")]
    assert [cell.cost_per_accepted_outcome for cell in matrix[1]] == [Decimal("6"), Decimal("2"), Decimal("1.2")]


@pytest.mark.parametrize("rate", [Decimal("0"), Decimal("0.004")])
def test_zero_accepted_outcomes_are_unavailable_and_never_silently_invented(rate):
    result = acceptance_review_sensitivity(
        generated_outputs=100, fixed_non_review_expenditure=Decimal("80"),
        acceptance_rate=rate, human_review_expenditure=Decimal("40"),
    )
    assert result.accepted_outcomes == 0
    assert result.cost_per_accepted_outcome is None


@pytest.mark.parametrize("fixed, review", [(-1, 0), (0, -1), ("NaN", 1), (0, "Infinity")])
def test_negative_or_non_finite_expenditure_is_rejected(fixed, review):
    with pytest.raises(ValidationError):
        acceptance_review_sensitivity(
            generated_outputs=100, fixed_non_review_expenditure=Decimal(str(fixed)),
            acceptance_rate=Decimal("0.6"), human_review_expenditure=Decimal(str(review)),
        )


@pytest.mark.parametrize("rate", [Decimal("-0.01"), Decimal("1.01")])
def test_acceptance_rate_outside_inclusive_boundaries_is_rejected(rate):
    with pytest.raises(ValidationError, match="between 0 and 1"):
        acceptance_review_sensitivity(
            generated_outputs=100, fixed_non_review_expenditure=Decimal("80"),
            acceptance_rate=rate, human_review_expenditure=Decimal("40"),
        )


def test_acceptance_boundaries_and_half_up_integer_count_rule():
    zero = acceptance_review_sensitivity(
        generated_outputs=9, fixed_non_review_expenditure=Decimal("1"),
        acceptance_rate=Decimal("0"), human_review_expenditure=Decimal("0"),
    )
    full = acceptance_review_sensitivity(
        generated_outputs=9, fixed_non_review_expenditure=Decimal("1"),
        acceptance_rate=Decimal("1"), human_review_expenditure=Decimal("0"),
    )
    half_up = acceptance_review_sensitivity(
        generated_outputs=5, fixed_non_review_expenditure=Decimal("1"),
        acceptance_rate=Decimal("0.10"), human_review_expenditure=Decimal("0"),
    )
    assert zero.accepted_outcomes == 0
    assert full.accepted_outcomes == 9
    assert half_up.accepted_outcomes == 1


def test_generated_output_count_requires_non_negative_integer():
    for value in (-1, True, 3.5):
        with pytest.raises(ValidationError, match="non-negative integer"):
            acceptance_review_sensitivity(
                generated_outputs=value, fixed_non_review_expenditure=Decimal("0"),
                acceptance_rate=Decimal("0.5"), human_review_expenditure=Decimal("0"),
            )


def test_calculator_heatmap_renders_updates_and_resets_without_persisting_records(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SWE_WORKBENCH_DIR", str(tmp_path / "workbench"))
    monkeypatch.setenv("SWE_EVALUATION_DIR", str(tmp_path / "evaluation"))
    monkeypatch.delenv("SWE_PUBLIC_MODE", raising=False)
    monkeypatch.delenv("SWE_DEMONSTRATION_ONLY", raising=False)
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    rendered = AppTest.from_file(str(app_path), default_timeout=30).run()
    rendered.radio(key="workspace-mode").set_value("Economics Calculator").run()
    assert not list(rendered.exception), [item.value for item in rendered.exception]
    assert any("Illustrative sensitivity analysis. Not experimental findings." in item.value for item in rendered.warning)
    assert any("varies a modeled acceptance/outcome rate and reviewer expenditure" in item.value for item in rendered.caption)
    assert any(item.label == "Cost per accepted outcome" and item.value == "$2.0000" for item in rendered.metric)

    rendered.select_slider(key="sensitivity-selected-rate").set_value("20%").run()
    assert any(item.label == "Cost per accepted outcome" and item.value == "$6.0000" for item in rendered.metric)
    rendered.number_input(key="sensitivity-baseline-rate").set_value(0).run()
    assert any(item.label == "Baseline cost / accepted" and "Unavailable" in item.value for item in rendered.metric)
    assert not list(rendered.exception), [item.value for item in rendered.exception]

    rendered.button(key="sensitivity-reset").click().run()
    assert rendered.number_input(key="sensitivity-baseline-rate").value == 60
    assert rendered.number_input(key="sensitivity-fixed-cost").value == 80.0
    assert any(item.label == "Baseline cost / accepted" and item.value == "$2.0000" for item in rendered.metric)
    rendered.button(key="sensitivity-load-published").click().run()
    assert rendered.number_input(key="sensitivity-fixed-cost").value == 70.0
    assert rendered.number_input(key="sensitivity-baseline-review").value == 50.0
    assert any(item.label == "Baseline cost / accepted" and item.value == "$2.0000" for item in rendered.metric)
    assert not list((tmp_path / "workbench").rglob("*.json"))
    assert not list((tmp_path / "evaluation").rglob("*.json"))

    rendered.radio(key="calculator-mode").set_value("Recorded practice session").run()
    assert any("This grid is a separate hypothetical analysis" in item.value for item in rendered.info)
    assert not list(rendered.exception), [item.value for item in rendered.exception]
