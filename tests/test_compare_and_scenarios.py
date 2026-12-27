"""Scenario and sensitivity tests for deterministic workflow comparisons."""

import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.economics.compare import compare_workflows
from synthetic_work_economics.economics.costs import quantize_currency
from synthetic_work_economics.economics.sensitivity import (
    sweep_accepted_counts,
    sweep_exception_rate,
    sweep_review_minutes,
)
from synthetic_work_economics.models import ModelCostProfile, ModelIdentity, OutcomeRecord
from synthetic_work_economics.scenarios.loader import load_scenario

INVOICE_SCENARIO_PATH = (
    Path(__file__).resolve().parents[1] / "examples" / "invoice_processing" / "scenario.json"
)


class InvoiceScenarioAndSensitivityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scenario = load_scenario(INVOICE_SCENARIO_PATH)
        self.zero_rate_profile = ModelCostProfile(
            model_identity=ModelIdentity(provider="ollama", model_name="local-model", model_tag="latest"),
            currency="USD",
            input_rate_per_million_tokens=Decimal("0"),
            output_rate_per_million_tokens=Decimal("0"),
            rate_source="user-defined",
            notes="Explicit $0/token local chargeback assumption for baseline verification",
        )

    def test_invoice_scenario_reproduces_architecture_acceptance_criteria(self) -> None:
        result = compare_workflows(
            self.scenario,
            self.zero_rate_profile,
            run_id="invoice-baseline",
            created_at="2026-12-19T00:00:00+00:00",
        )
        self.assertEqual(quantize_currency(result.manual_total_cost), Decimal("480.00"))
        self.assertEqual(quantize_currency(result.agent_modeled_total_cost), Decimal("232.00"))
        self.assertEqual(quantize_currency(result.absolute_cost_difference), Decimal("248.00"))
        self.assertEqual(quantize_currency(result.percentage_difference, "0.1"), Decimal("51.7"))
        self.assertEqual(quantize_currency(result.manual_cost_per_accepted_outcome), Decimal("4.80"))
        self.assertEqual(quantize_currency(result.agent_cost_per_accepted_outcome), Decimal("2.32"))
        self.assertIsNone(result.measured_inference)

    def test_invoice_scenario_without_rates_reports_unavailable_token_cost(self) -> None:
        result = compare_workflows(self.scenario, cost_profile=None)
        self.assertIsNone(result.theoretical_token_cost)
        self.assertIsNone(result.agent_modeled_total_cost)
        self.assertIsNone(result.agent_cost_per_accepted_outcome)
        self.assertEqual(quantize_currency(result.human_workflow_cost_agent), Decimal("192.00"))
        self.assertEqual(quantize_currency(result.platform_allocation), Decimal("40.00"))
        self.assertEqual(quantize_currency(result.agent_non_token_cost), Decimal("232.00"))
        self.assertTrue(any("theoretical_token_cost unavailable" in msg for msg in result.unavailable_measurements))

    def test_negative_savings_are_preserved_and_not_suppressed(self) -> None:
        high_review = replace(self.scenario, agent_review_minutes=Decimal("10"))
        result = compare_workflows(high_review, self.zero_rate_profile)
        self.assertGreater(result.agent_modeled_total_cost, result.manual_total_cost)
        self.assertLess(result.absolute_cost_difference, Decimal("0"))
        self.assertLess(result.percentage_difference, Decimal("0"))

    def test_sensitivity_exception_rate_changes_economic_outcome(self) -> None:
        points = sweep_exception_rate(
            self.scenario,
            [Decimal("0.05"), Decimal("0.15"), Decimal("0.60"), Decimal("0.90")],
            self.zero_rate_profile,
        )
        costs = [p.agent_modeled_total_cost for p in points]
        self.assertEqual(costs, sorted(costs))
        self.assertGreater(points[0].absolute_cost_difference, Decimal("0"))
        self.assertLess(points[-1].absolute_cost_difference, Decimal("0"))

    def test_sensitivity_review_time_changes_economic_outcome(self) -> None:
        points = sweep_review_minutes(
            self.scenario,
            [Decimal("1"), Decimal("2"), Decimal("8")],
            self.zero_rate_profile,
        )
        self.assertGreater(points[0].absolute_cost_difference, Decimal("0"))
        self.assertLess(points[-1].absolute_cost_difference, Decimal("0"))

    def test_sensitivity_lower_acceptance_rate_increases_cost_per_accepted_outcome(self) -> None:
        points = sweep_accepted_counts(
            self.scenario,
            [100, 80, 50, 0],
            self.zero_rate_profile,
        )
        self.assertEqual(quantize_currency(points[0].agent_cost_per_accepted_outcome), Decimal("2.32"))
        self.assertEqual(quantize_currency(points[1].agent_cost_per_accepted_outcome), Decimal("2.90"))
        self.assertEqual(quantize_currency(points[2].agent_cost_per_accepted_outcome), Decimal("4.64"))
        self.assertIsNone(points[3].agent_cost_per_accepted_outcome)

    def test_unestablished_outcomes_in_scenario_do_not_infer_acceptance(self) -> None:
        no_outcomes = replace(self.scenario, agent_outcomes=OutcomeRecord(generated=100, accepted_established=False))
        result = compare_workflows(no_outcomes, self.zero_rate_profile)
        self.assertIsNone(result.agent_cost_per_accepted_outcome)
        self.assertTrue(
            any("agent cost_per_accepted_outcome unavailable" in msg for msg in result.unavailable_measurements)
        )


if __name__ == "__main__":
    unittest.main()
