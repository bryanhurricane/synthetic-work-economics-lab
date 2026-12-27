"""Handoff 2P regression coverage for economic integrity and calculator views."""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from synthetic_work_economics.economics.calculator import article_scenario, hypothetical_export
from synthetic_work_economics.economics.compare import compare_workflows
from synthetic_work_economics.economics.outcomes import cost_per_accepted_outcome, summarize_outcomes
from synthetic_work_economics.economics.sensitivity import sweep_accepted_counts
from synthetic_work_economics.experiments.invoice_processing import (
    ManualWorkflow, contract_to_dict, evaluate_invoice, load_practice_invoices,
    load_practice_references, new_session, output_from_evaluation,
    reconstruct_session_economics, reconstruct_session_results, score_workflow_output,
    summarize_batch, Decision, DecisionRecord, EventLog, derived_measurement_export,
)
from synthetic_work_economics.models import OutcomeRecord, ValidationError, WorkflowScenario
from synthetic_work_economics.scenarios.loader import parse_scenario


class Handoff2PEconomicIntegrityTests(unittest.TestCase):
    def test_article_example_reproduces_published_arithmetic(self):
        result = article_scenario()
        self.assertEqual(result["total_cost"], Decimal("120"))
        self.assertEqual(result["generation_cost_per_output"], Decimal("0.4"))
        self.assertEqual(result["total_cost_per_generated_output"], Decimal("1.2"))
        self.assertEqual(result["accepted_outcome_cost"], Decimal("2"))
        self.assertEqual(result["rejected_outputs"], 40)
        self.assertIsNone(result["independently_verified_outcome_cost"])
        self.assertIsNone(result["realized_economic_value"])

    def test_outcomes_reject_impossible_population_and_preserve_unknown_stages(self):
        with self.assertRaisesRegex(ValidationError, "population"):
            OutcomeRecord(generated=10, submitted=10, reviewed=0, accepted=1_000)
        with self.assertRaisesRegex(ValidationError, "accepted and rejected"):
            OutcomeRecord(submitted=10, reviewed=10, accepted=8, rejected=5)
        unknown = OutcomeRecord(generated=0, accepted=0, accepted_established=False)
        self.assertIsNone(summarize_outcomes(unknown)["submitted"])
        self.assertFalse(unknown.accepted_established)
        manual = OutcomeRecord(generated=None, submitted=10, reviewed=10, accepted=8, rejected=2)
        self.assertIsNone(manual.generated)
        self.assertEqual(cost_per_accepted_outcome(Decimal("70"), manual)[0], Decimal("8.75"))

    def test_scenario_json_distinguishes_absent_zero_and_unestablished_outcomes(self):
        base = {"scenario_id": "s", "scenario_version": "1", "description": "test", "workload_volume": 10, "input_tokens_per_item": 0, "output_tokens_per_item": 0, "hourly_labor_rate": "1", "manual_processing_minutes": "1", "agent_review_minutes": "0", "exception_rate": "0", "exception_handling_minutes": "0"}
        parsed = parse_scenario({**base, "agent_outcomes": {}})
        self.assertIsNone(parsed.agent_outcomes.generated if parsed.agent_outcomes else "absent")
        self.assertIsNone(parsed.agent_outcomes.submitted if parsed.agent_outcomes else "absent")
        self.assertFalse(parsed.agent_outcomes.accepted_established if parsed.agent_outcomes else True)
        explicit_zero = parse_scenario({**base, "agent_outcomes": {"generated": 0, "accepted": 0}})
        self.assertEqual(explicit_zero.agent_outcomes.generated, 0)
        self.assertTrue(explicit_zero.agent_outcomes.accepted_established)

    def test_rework_events_do_not_inflate_unique_cohort_outcomes(self):
        outcomes = OutcomeRecord(generated=10, submitted=10, reviewed=10, accepted=6, rejected=4, corrected=22, reworked=19)
        self.assertEqual(outcomes.accepted + outcomes.rejected, 10)
        self.assertEqual(outcomes.corrected, 22)

    def test_sensitivity_sweep_rejects_impossible_accepted_count(self):
        scenario = WorkflowScenario("s", "1", "test", "USD", 10, 0, 0, Decimal("1"), Decimal("1"), Decimal("1"), Decimal("0"), Decimal("0"), agent_outcomes=OutcomeRecord(submitted=10, reviewed=10, accepted=5, rejected=5))
        with self.assertRaisesRegex(ValidationError, "cohort size 10"):
            sweep_accepted_counts(scenario, [11])

    def test_hypothetical_scenarios_are_deterministic_and_unknown_cost_stays_unknown(self):
        scenario = WorkflowScenario("s", "1", "test", "USD", 10, 10, 5, Decimal("60"), Decimal("4"), Decimal("1"), Decimal("0"), Decimal("0"), agent_outcomes=OutcomeRecord(generated=10, submitted=10, reviewed=10, accepted=7, rejected=3))
        first = compare_workflows(scenario, run_id="same", created_at="fixed")
        second = compare_workflows(scenario, run_id="same", created_at="fixed")
        self.assertEqual(first.agent_modeled_total_cost, second.agent_modeled_total_cost)
        self.assertIsNone(first.agent_modeled_total_cost)
        self.assertIsNone(first.cost_per_independently_verified_accepted)
        self.assertEqual(first.independently_verified_accepted_count, None)
        self.assertTrue(first.cost_shifting_warnings)

    def test_exposure_distinguishes_unknown_zero_partial_and_positive(self):
        invoices = load_practice_invoices(); references = load_practice_references()
        cases = []
        for invoice in list(invoices.values())[:2]:
            output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
            cases.append(score_workflow_output(references[invoice.case_id], output, workflow_id="manual"))
        unknown = summarize_batch("manual", cases, total_workflow_cost=Decimal("10"), accepted_count=1)
        self.assertEqual(unknown.financial_exposure_status, "unknown")
        self.assertIsNone(unknown.financial_exposure_known_total)
        zero = summarize_batch("manual", cases, total_workflow_cost=Decimal("10"), accepted_count=1, exposure_by_case={case.case_id: Decimal("0") for case in cases})
        self.assertEqual(zero.financial_exposure_status, "confirmed_zero")
        self.assertEqual(zero.financial_exposure_known_total, Decimal("0"))
        partial = summarize_batch("manual", cases, total_workflow_cost=Decimal("10"), accepted_count=1, exposure_by_case={cases[0].case_id: Decimal("12.50"), cases[1].case_id: None})
        self.assertEqual(partial.financial_exposure_status, "partially_assessed")
        self.assertEqual(partial.financial_exposure_known_total, Decimal("12.50"))
        positive = summarize_batch("manual", cases, total_workflow_cost=Decimal("10"), accepted_count=1, exposure_by_case={case.case_id: Decimal("1") for case in cases})
        self.assertEqual(positive.financial_exposure_status, "known_positive")
        missing_key = summarize_batch("manual", cases, total_workflow_cost=Decimal("10"), accepted_count=1, exposure_by_case={cases[0].case_id: Decimal("2")})
        self.assertEqual(missing_key.financial_exposure_status, "partially_assessed")
        self.assertEqual(missing_key.financial_exposure_known_total, Decimal("2"))

    def test_incorrect_acceptance_always_triggers_quality_warning(self):
        invoices = load_practice_invoices(); references = load_practice_references()
        invoice = invoices["practice-003"]
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        wrong = type(output)(output.case_id, output.workflow_id, output.fields, output.validation_results, output.discrepancy_indicators, "Accept", None, (), {}, "completed")
        score = score_workflow_output(references[invoice.case_id], wrong, workflow_id="manual")
        summary = summarize_batch("manual", [score], total_workflow_cost=Decimal("1"), accepted_count=1, exposure_by_case={invoice.case_id: Decimal("0")})
        self.assertEqual(summary.incorrectly_accepted_count, 1)
        self.assertTrue(any("incorrect acceptance" in item.lower() for item in summary.quality_warnings))

    def test_recorded_session_snapshot_uses_authoritative_reconstruction_and_keeps_export_separate(self):
        invoices = load_practice_invoices(); references = load_practice_references()
        invoice = invoices["practice-001"]
        session = new_session("practice", [invoice.case_id], workflow_id="manual")
        run = ManualWorkflow().process(invoice, output=output_from_evaluation(invoice, "manual", evaluate_invoice(invoice)), timestamp_utc="2026-12-26T00:00:00Z", human_effort_ms=Decimal("12000"))
        payload = {"reviewed_output": contract_to_dict(run.output), "events": [contract_to_dict(event) for event in run.events]}
        session.record_decision(DecisionRecord(invoice.case_id, "manual", run.output.decision.value, "2026-12-26T00:00:00Z", payload))
        session.settings["hourly_labor_rate"] = "60"
        authoritative = reconstruct_session_results(session, references, invoices)
        snapshot = reconstruct_session_economics(session, references, invoices)
        self.assertEqual(snapshot["completed_dispositions"], len([item for item in authoritative if item.score]))
        self.assertEqual(snapshot["correctly_dispositioned_count"], sum(item.score.outcome.value.startswith("correctly_") for item in authoritative if item.score))
        original = json.dumps(asdict(session), sort_keys=True)
        export = hypothetical_export(mode="evidence-derived", scenario_id="test", source_session_id=session.session_id, assumptions={"hourly": Decimal("99")}, outputs={"cost": Decimal("1.25")})
        self.assertEqual(export["provenance"], "evidence-derived analysis")
        self.assertEqual(json.dumps(asdict(session), sort_keys=True), original)

    def test_results_calculator_and_export_preserve_unknown_partial_and_zero_exposure(self):
        invoices = load_practice_invoices()
        references = load_practice_references()
        unknown_source = replace(invoices["practice-003"], total=None)
        positive_source = replace(
            invoices["practice-004"],
            line_items=(replace(invoices["practice-004"].line_items[0], amount=Decimal("1210.00")),),
        )
        zero_source = invoices["practice-001"]
        selected = {item.case_id: item for item in (unknown_source, positive_source, zero_source)}
        session = new_session("practice", list(selected), workflow_id="manual")

        for source in selected.values():
            output = output_from_evaluation(source, "manual", evaluate_invoice(source))
            if source.case_id != zero_source.case_id:
                output = replace(output, decision=Decision.ACCEPT, primary_escalation_reason=None, secondary_escalation_reasons=())
            session.record_decision(DecisionRecord(
                source.case_id, "manual", output.decision.value, "2026-12-26T00:00:00Z",
                {"reviewed_output": contract_to_dict(output), "events": [contract_to_dict(EventLog(source.case_id, "manual", "input_received", "2026-12-26T00:00:00Z"))], "source_invoice": contract_to_dict(source)},
            ))

        results = reconstruct_session_results(session, references, selected)
        calculator = reconstruct_session_economics(session, references, selected)
        exported = {item["case_id"]: item for item in derived_measurement_export(session, references, selected)}
        self.assertIsNone(next(item for item in results if item.case_id == unknown_source.case_id).exposure.potential_exposure)
        self.assertEqual(calculator["financial_exposure_status"], "partially_assessed")
        self.assertEqual(calculator["financial_exposure_known_total"], Decimal("10.00"))
        self.assertEqual(exported[unknown_source.case_id]["financial_exposure_status"], "unknown")
        self.assertIsNone(exported[unknown_source.case_id]["financial_exposure"]["potential_exposure"])
        self.assertEqual(exported[zero_source.case_id]["financial_exposure_status"], "confirmed_zero")
        self.assertEqual(exported[zero_source.case_id]["financial_exposure"]["potential_exposure"], "0.00")


class Handoff2PCalculatorAppTests(unittest.TestCase):
    def test_overview_navigates_to_offline_published_calculator(self):
        from streamlit.testing.v1 import AppTest
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "1", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}), patch("app._readiness", side_effect=AssertionError("calculator must not contact Ollama")):
            rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
            self.assertFalse(list(rendered.exception))
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Overview")
            rendered.button(key="overview-open-economics-calculator").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(item.label == "Total synthetic work cost" and item.value == "$120.00" for item in rendered.metric))
            self.assertTrue(any(item.label == "Accepted outcome cost" and item.value == "$2.0000" for item in rendered.metric))
            self.assertTrue(any("Continue to invoice demonstration" in item.label for item in rendered.button))

    def test_hypothetical_calculator_path_renders_warnings_and_sensitivity(self):
        from streamlit.testing.v1 import AppTest
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "1"}):
            rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
            rendered.button(key="overview-open-economics-calculator").click().run()
            rendered.radio(key="calculator-mode").set_value("Hypothetical workflows").run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(item.label == "Manual workflow cost" for item in rendered.metric))
            self.assertTrue(any("Sensitivity analysis" in item.label for item in rendered.expander))

    def test_results_action_routes_to_read_only_session_calculator(self):
        from streamlit.testing.v1 import AppTest
        from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore, new_session
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "0"}):
            WorkbenchStore(workbench).save(new_session("practice", ["practice-001"], workflow_id="manual"))
            rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
            rendered.radio(key="workspace-mode").set_value("Results").run()
            action = next(item for item in rendered.button if item.label == "Explore this session in Economics Calculator")
            action.click().run()
            self.assertFalse(list(rendered.exception))
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Economics Calculator")
            self.assertEqual(rendered.radio(key="calculator-mode").value, "Recorded practice session")
            self.assertTrue(any(item.label == "Recorded practice session" for item in rendered.selectbox))


if __name__ == "__main__":
    unittest.main()
