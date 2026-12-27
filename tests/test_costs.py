"""Deterministic unit tests for token, labor, and double-counting cost rules."""

import sys
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.economics.costs import (
    calculate_agent_human_costs,
    calculate_labor_cost,
    calculate_token_cost,
    quantize_currency,
)
from synthetic_work_economics.models import (
    ModelCostProfile,
    ModelIdentity,
    ValidationError,
    WorkflowScenario,
)


class CostCalculationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.identity = ModelIdentity(provider="ollama", model_name="llama3.2", model_tag="latest")

    def test_token_cost_decimal_precision(self) -> None:
        profile = ModelCostProfile(
            model_identity=self.identity,
            currency="USD",
            input_rate_per_million_tokens=Decimal("3.00"),
            output_rate_per_million_tokens=Decimal("15.00"),
            rate_source="user-defined",
        )
        in_cost, out_cost, total, reason = calculate_token_cost(
            input_tokens=150_000,
            output_tokens=35_000,
            cost_profile=profile,
            expected_currency="USD",
        )
        self.assertIsNone(reason)
        self.assertEqual(in_cost, Decimal("0.450000"))
        self.assertEqual(out_cost, Decimal("0.525000"))
        self.assertEqual(total, Decimal("0.975000"))
        self.assertEqual(quantize_currency(total), Decimal("0.98"))

    def test_missing_cost_profile_never_fabricates_rates(self) -> None:
        in_cost, out_cost, total, reason = calculate_token_cost(1000, 500, None, "USD")
        self.assertIsNone(in_cost)
        self.assertIsNone(out_cost)
        self.assertIsNone(total)
        self.assertIn("no model cost profile", reason)

        unconfigured = ModelCostProfile(model_identity=self.identity, currency="USD", rate_source="unconfigured")
        _, _, total2, reason2 = calculate_token_cost(1000, 500, unconfigured, "USD")
        self.assertIsNone(total2)
        self.assertIn("not configured", reason2)

    def test_currency_mismatch_is_rejected(self) -> None:
        profile = ModelCostProfile(
            model_identity=self.identity,
            currency="EUR",
            input_rate_per_million_tokens=Decimal("1"),
            output_rate_per_million_tokens=Decimal("2"),
            rate_source="user-defined",
        )
        with self.assertRaises(ValidationError):
            calculate_token_cost(1000, 500, profile, "USD")

    def test_labor_cost_conversion(self) -> None:
        self.assertEqual(calculate_labor_cost(Decimal("30"), Decimal("36")), Decimal("18.0"))
        with self.assertRaises(ValidationError):
            calculate_labor_cost(Decimal("-1"), Decimal("36"))

    def test_double_counting_guard_rejects_overlapping_correction(self) -> None:
        with self.assertRaises(ValidationError):
            WorkflowScenario(
                scenario_id="overlap-test",
                scenario_version="1.0",
                description="Invalid overlapping correction",
                currency="USD",
                workload_volume=10,
                input_tokens_per_item=100,
                output_tokens_per_item=50,
                hourly_labor_rate=Decimal("30"),
                manual_processing_minutes=Decimal("5"),
                agent_review_minutes=Decimal("1"),
                exception_rate=Decimal("0.1"),
                exception_handling_minutes=Decimal("5"),
                correction_rate=Decimal("0.1"),
                correction_minutes=Decimal("5"),
                exception_includes_correction=True,
            )

    def test_separate_correction_and_rework_labor(self) -> None:
        scenario = WorkflowScenario(
            scenario_id="rework-test",
            scenario_version="1.0",
            description="Separate correction and rework",
            currency="USD",
            workload_volume=100,
            input_tokens_per_item=100,
            output_tokens_per_item=50,
            hourly_labor_rate=Decimal("60"),
            manual_processing_minutes=Decimal("10"),
            agent_review_minutes=Decimal("1"),
            exception_rate=Decimal("0.10"),
            exception_handling_minutes=Decimal("6"),
            correction_rate=Decimal("0.05"),
            correction_minutes=Decimal("6"),
            rework_rate=Decimal("0.02"),
            rework_minutes=Decimal("15"),
        )
        costs = calculate_agent_human_costs(scenario)
        self.assertEqual(costs.review, Decimal("100"))
        self.assertEqual(costs.exception_handling, Decimal("60"))
        self.assertEqual(costs.correction, Decimal("30"))
        self.assertEqual(costs.rework, Decimal("30"))
        self.assertEqual(costs.total, Decimal("220"))


if __name__ == "__main__":
    unittest.main()
