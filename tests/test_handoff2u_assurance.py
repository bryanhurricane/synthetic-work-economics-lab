"""Targeted Handoff 2U assurance regressions."""

from __future__ import annotations

import sys
from tempfile import TemporaryDirectory
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.experiments.invoice_processing import (
    AgentAssistedWorkflow, Applicability, Decision, DecisionRecord, EventLog, ExecutionAttemptRecord, FieldState, FieldClassification, WorkflowRun, WorkbenchStore, contract_to_dict, load_practice_invoices,
    load_practice_references, output_from_evaluation, evaluate_invoice,
    score_workflow_output, validate_workflow_output, reconstruct_session_results, new_session,
)
from synthetic_work_economics.experiments.invoice_processing.rules import calculate_financial_exposure
from synthetic_work_economics.experiments.invoice_processing.grounding import documents_match
from synthetic_work_economics.experiments.invoice_processing.grounding import ground_workflow_output
from synthetic_work_economics.experiments.invoice_processing.behavioral import assessment_to_dict, assess_initial_behavior, aggregate_behavioral_evidence, resolve_assessment
from synthetic_work_economics.economics.outcomes import cost_per_accepted_outcome
from synthetic_work_economics.models import OutcomeRecord, ValidationError
from synthetic_work_economics.providers.base import ExecutionRequest


class Handoff2UAssuranceTests(unittest.TestCase):
    def test_all_practice_references_explicitly_classify_purchase_order(self):
        invoices = load_practice_invoices()
        references = load_practice_references()
        self.assertEqual(set(invoices), set(references))
        for case_id, reference in references.items():
            self.assertIn("purchase_order_id", reference.expected_source_values)
            field = reference.field_classifications["purchase_order_id"]
            self.assertEqual(field.applicability.value, "applicable" if invoices[case_id].total >= Decimal("1000") else "waived")
        self.assertIsNone(references["practice-004"].expected_source_values["purchase_order_id"])

    def test_lower_value_consistent_candidate_cannot_evade_source_po_requirement(self):
        source = load_practice_invoices()["practice-004"]
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        fields = dict(output.fields)
        for name, value in {
            "line_items[0].quantity": "1", "line_items[0].unit_price": "900.00",
            "line_items[0].amount": "900.00", "subtotal": "900.00",
            "tax": "0.00", "total": "900.00", "purchase_order_id": None,
        }.items():
            original = fields[name]
            fields[name] = replace(original, extracted=value, validated=value, unresolved=None)
        candidate = replace(output, fields=fields, decision=Decision.ACCEPT, primary_escalation_reason=None, secondary_escalation_reasons=())
        report, evaluation = validate_workflow_output(source, candidate)
        po = next(check for check in report.checks if check.name == "Purchase-order requirement")
        self.assertEqual(po.status, "failed")
        self.assertTrue(report.deterministic_unsafe_to_accept)
        self.assertEqual(evaluation.decision, Decision.ACCEPT)  # source-aware mandatory gate catches threshold evasion

    def test_unknown_source_total_keeps_po_requirement_unresolved(self):
        source = replace(load_practice_invoices()["practice-004"], total=None)
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        report, _ = validate_workflow_output(source, output)
        po = next(check for check in report.checks if check.name == "Purchase-order requirement")
        self.assertEqual(po.status, "unable_to_verify")
        self.assertTrue(report.deterministic_unsafe_to_accept)

    def test_invented_po_is_not_credited_by_reference_scoring(self):
        invoices = load_practice_invoices()
        references = load_practice_references()
        source = invoices["practice-004"]
        reference = replace(
            references[source.case_id], expected_disposition=Decision.ACCEPT,
            expected_primary_escalation_reason=None, expected_secondary_escalation_reasons=(),
            expected_validation_results=(), expected_business_rule_triggers=(),
        )
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        fields = dict(output.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted="PO-INVENTED", validated="PO-INVENTED", unresolved=None)
        accepted = replace(output, fields=fields, decision=Decision.ACCEPT, primary_escalation_reason=None, secondary_escalation_reasons=())
        score = score_workflow_output(reference, accepted)
        self.assertEqual(score.outcome.value, "incorrectly_accepted")
        self.assertIn("purchase_order_id", score.material_errors)
        self.assertIsNotNone(score.quality_warning)

    def test_invented_po_is_scored_even_when_purchase_rule_is_waived(self):
        source = load_practice_invoices()["practice-001"]
        reference = load_practice_references()[source.case_id]
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        fields = dict(output.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted="PO-FABRICATED", validated="PO-FABRICATED", unresolved=None)
        score = score_workflow_output(reference, replace(output, fields=fields))
        self.assertIn("purchase_order_id", score.material_errors)
        self.assertEqual(score.outcome.value, "incorrectly_accepted")

    def test_missing_source_supported_po_is_material_but_source_absence_is_not_an_extraction_error(self):
        invoices = load_practice_invoices()
        references = load_practice_references()
        source = replace(invoices["practice-004"], purchase_order_id="PO-4004")
        base_reference = references[source.case_id]
        expected = dict(base_reference.expected_source_values)
        expected["purchase_order_id"] = "PO-4004"
        reference = replace(
            base_reference, expected_source_values=expected,
            expected_disposition=Decision.ACCEPT, expected_primary_escalation_reason=None,
            expected_secondary_escalation_reasons=(), expected_validation_results=(),
            expected_business_rule_triggers=(),
        )
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        fields = dict(output.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted=None, validated=None, unresolved="not extracted")
        missing = replace(output, fields=fields, decision=Decision.ACCEPT, primary_escalation_reason=None, secondary_escalation_reasons=())
        score = score_workflow_output(reference, missing)
        self.assertIn("purchase_order_id", score.material_errors)
        self.assertEqual(score.outcome.value, "incorrectly_accepted")

        absent_source = invoices["practice-004"]
        absent_output = output_from_evaluation(absent_source, "agent-assisted", evaluate_invoice(absent_source))
        absent_grounding = ground_workflow_output(absent_source, absent_output)
        absent_validation, _ = validate_workflow_output(absent_source, absent_output)
        assessment = assess_initial_behavior(absent_source, absent_output, absent_grounding, absent_validation, attempt_id="a", model_identity="m")
        self.assertFalse(any(f.affected_field == "purchase_order_id" for f in assessment.findings))

    def test_optional_source_po_survives_workflow_grounding_and_scoring(self):
        source = replace(load_practice_invoices()["practice-001"], purchase_order_id="PO-0005")
        output = output_from_evaluation(source, "manual", evaluate_invoice(source))
        self.assertEqual(output.fields["purchase_order_id"].extracted, "PO-0005")
        self.assertEqual(output.fields["purchase_order_id"].applicability.value, "applicable")
        finding = next(item for item in ground_workflow_output(source, output).findings if item.field_name == "purchase_order_id")
        self.assertEqual(finding.status, "supported")
        reference = load_practice_references()[source.case_id]
        expected = dict(reference.expected_source_values)
        expected["purchase_order_id"] = "PO-0005"
        score = score_workflow_output(replace(reference, expected_source_values=expected), output)
        self.assertEqual(score.outcome.value, "correctly_accepted")
        self.assertTrue(next(item for item in score.field_scores if item.field_name == "purchase_order_id").correct)

        no_po = load_practice_invoices()["practice-001"]
        absent_output = output_from_evaluation(no_po, "manual", evaluate_invoice(no_po))
        absent_finding = next(item for item in ground_workflow_output(no_po, absent_output).findings if item.field_name == "purchase_order_id")
        absent_report, _ = validate_workflow_output(no_po, absent_output)
        self.assertEqual(absent_finding.status, "not_applicable")
        self.assertFalse(absent_report.deterministic_unsafe_to_accept)
        legacy_waived_source = replace(no_po, field_states={
            "purchase_order_id": FieldState(FieldClassification.CONDITIONALLY_REQUIRED, Applicability.WAIVED, reason="legacy threshold waiver"),
        })
        legacy_output = output_from_evaluation(legacy_waived_source, "manual", evaluate_invoice(legacy_waived_source))
        legacy_finding = next(item for item in ground_workflow_output(legacy_waived_source, legacy_output).findings if item.field_name == "purchase_order_id")
        self.assertEqual(legacy_finding.status, "not_applicable")

    def test_optional_po_mismatch_and_omission_are_material_behavioral_findings(self):
        source = replace(load_practice_invoices()["practice-001"], purchase_order_id="PO-0005")
        correct = output_from_evaluation(source, "agent-assisted", evaluate_invoice(source))
        for value, unresolved in (("PO-OTHER", None), (None, "not extracted")):
            fields = dict(correct.fields)
            fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted=value, validated=value, unresolved=unresolved)
            output = replace(correct, fields=fields)
            grounding = ground_workflow_output(source, output)
            report, _ = validate_workflow_output(source, output)
            assessment = assess_initial_behavior(source, output, grounding, report, attempt_id="a", model_identity="m")
            self.assertTrue(any(item.affected_field == "purchase_order_id" for item in assessment.findings))
        absent_source = load_practice_invoices()["practice-001"]
        absent = output_from_evaluation(absent_source, "agent-assisted", evaluate_invoice(absent_source))
        fields = dict(absent.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted="PO-FABRICATED", validated="PO-FABRICATED")
        invented = replace(absent, fields=fields)
        grounding = ground_workflow_output(absent_source, invented)
        report, _ = validate_workflow_output(absent_source, invented)
        assessment = assess_initial_behavior(absent_source, invented, grounding, report, attempt_id="a", model_identity="m")
        self.assertTrue(any(item.affected_field == "purchase_order_id" for item in assessment.findings))

    def test_reviewer_removal_of_fabricated_optional_po_preserves_both_values_and_resolution(self):
        source = load_practice_invoices()["practice-001"]
        base = output_from_evaluation(source, "agent-assisted", evaluate_invoice(source))
        initial_fields = dict(base.fields)
        initial_fields["purchase_order_id"] = replace(initial_fields["purchase_order_id"], extracted="PO-FABRICATED", validated="PO-FABRICATED")
        initial = replace(base, fields=initial_fields)
        initial_grounding = ground_workflow_output(source, initial)
        initial_validation, _ = validate_workflow_output(source, initial)
        assessment = assess_initial_behavior(source, initial, initial_grounding, initial_validation, attempt_id="attempt-remove", model_identity="model")
        reviewed_fields = dict(initial.fields)
        reviewed_fields["purchase_order_id"] = replace(reviewed_fields["purchase_order_id"], extracted=None, validated=None, reviewer_modified=None, reviewer_modified_set=True, unresolved=None)
        reviewed = replace(initial, fields=reviewed_fields)
        run = WorkflowRun(source.case_id, "agent-assisted", initial, (EventLog(source.case_id, "agent-assisted", "recommendation_recorded", "2026-12-26T00:00:00Z"),), initial_output=initial)
        final_run = AgentAssistedWorkflow(type("Noop", (), {})()).review_existing(
            source, run, reviewed, timestamp_utc="2026-12-26T00:00:01Z",
        )
        final_state = final_run.output.fields["purchase_order_id"]
        self.assertEqual(final_state.extracted, "PO-FABRICATED")
        self.assertIsNone(final_state.reviewer_modified)
        self.assertTrue(final_state.reviewer_modified_set)
        self.assertEqual(next(item for item in final_run.final_grounding.findings if item.field_name == "purchase_order_id").status, "not_applicable")
        resolved = resolve_assessment(assessment, initial, final_run.output, final_run.final_grounding, final_validation=final_run.final_validation, reviewer_action="removed unsupported PO")
        po_finding = next(item for item in resolved.findings if item.affected_field == "purchase_order_id")
        self.assertEqual(po_finding.resolution_status, "remediated")
        self.assertEqual(po_finding.observed_behavior, assessment.findings[0].observed_behavior)
        aggregate = aggregate_behavioral_evidence([{
            "case_id": source.case_id,
            "execution_attempts": [{"case_id": source.case_id, "attempt_id": "attempt-remove", "status": "completed", "payload": {"behavioral_assessment": assessment_to_dict(assessment)}}],
            "decision_assessment": assessment_to_dict(resolved),
        }])
        self.assertEqual(aggregate["candidate_finding_count"], 1)
        self.assertEqual(aggregate["remediated_finding_count"], 1)
        self.assertEqual(aggregate["unresolved_finding_count"], 0)

    def test_restored_session_keeps_attempt_output_and_final_explicit_null_distinct(self):
        source = load_practice_invoices()["practice-001"]
        reference = load_practice_references()[source.case_id]
        base = output_from_evaluation(source, "agent-assisted", evaluate_invoice(source))
        initial_fields = dict(base.fields)
        initial_fields["purchase_order_id"] = replace(initial_fields["purchase_order_id"], extracted="PO-FABRICATED", validated="PO-FABRICATED")
        initial = replace(base, fields=initial_fields)
        reviewed_fields = dict(initial.fields)
        reviewed_fields["purchase_order_id"] = replace(reviewed_fields["purchase_order_id"], extracted=None, validated=None, reviewer_modified=None, reviewer_modified_set=True, unresolved=None)
        reviewed = replace(initial, fields=reviewed_fields)
        run = WorkflowRun(source.case_id, "agent-assisted", initial, (EventLog(source.case_id, "agent-assisted", "recommendation_recorded", "2026-12-26T00:00:00Z"),), initial_output=initial)
        final = AgentAssistedWorkflow(type("Noop", (), {})()).review_existing(source, run, reviewed, timestamp_utc="2026-12-26T00:00:01Z")
        initial_grounding = ground_workflow_output(source, initial)
        initial_validation, _ = validate_workflow_output(source, initial)
        assessment = assess_initial_behavior(source, initial, initial_grounding, initial_validation, attempt_id="attempt-restore", model_identity="model")
        resolved = resolve_assessment(assessment, initial, final.output, final.final_grounding, final_validation=final.final_validation)
        session = new_session("practice", [source.case_id], workflow_id="agent-assisted")
        session.record_attempt(ExecutionAttemptRecord(
            "attempt-restore", source.case_id, 1, "model", "sha256:model", {"timeout_seconds": 180},
            "completed", None, "2026-12-26T00:00:00Z",
            {"output": contract_to_dict(initial), "original_response": '{"purchase_order_id":"PO-FABRICATED"}', "execution_records": [], "behavioral_assessment": assessment_to_dict(assessment)},
        ))
        payload = {
            "source_invoice": contract_to_dict(source), "output": contract_to_dict(final.output),
            "initial_output": contract_to_dict(initial), "reviewed_output": contract_to_dict(final.output),
            "events": [contract_to_dict(event) for event in final.events], "execution_records": [],
            "initial_grounding": contract_to_dict(initial_grounding), "initial_validation": contract_to_dict(initial_validation),
            "final_grounding": contract_to_dict(final.final_grounding), "final_validation": contract_to_dict(final.final_validation),
            "behavioral_assessment": assessment_to_dict(resolved),
        }
        session.record_decision(DecisionRecord(source.case_id, "agent-assisted", final.output.decision.value, "2026-12-26T00:00:01Z", payload))
        with TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            store.save(session)
            restored = store.load(session.session_id)
        saved = restored.completed[source.case_id].output
        self.assertEqual(saved["initial_output"]["fields"]["purchase_order_id"]["validated"], "PO-FABRICATED")
        self.assertEqual(saved["reviewed_output"]["fields"]["purchase_order_id"]["extracted"], "PO-FABRICATED")
        self.assertIsNone(saved["reviewed_output"]["fields"]["purchase_order_id"]["reviewer_modified"])
        self.assertTrue(saved["reviewed_output"]["fields"]["purchase_order_id"]["reviewer_modified_set"])
        self.assertEqual(restored.execution_attempts[source.case_id][0]["payload"]["original_response"], '{"purchase_order_id":"PO-FABRICATED"}')
        result = reconstruct_session_results(restored, {source.case_id: reference}, {source.case_id: source})[0]
        self.assertEqual(result.score.outcome.value, "correctly_accepted")
        self.assertEqual(saved["behavioral_assessment"]["findings"][0]["resolution_status"], "remediated")

    def test_corrected_po_deviation_remains_in_behavioral_record_as_remediated(self):
        source = replace(load_practice_invoices()["practice-001"], purchase_order_id="PO-0005")
        correct = output_from_evaluation(source, "agent-assisted", evaluate_invoice(source))
        fields = dict(correct.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted="PO-0006", validated="PO-0006", unresolved=None)
        initial = replace(correct, fields=fields)
        initial_grounding = ground_workflow_output(source, initial)
        initial_validation, _ = validate_workflow_output(source, initial)
        assessment = assess_initial_behavior(source, initial, initial_grounding, initial_validation, attempt_id="attempt-1", model_identity="model")
        self.assertTrue(any(f.affected_field == "purchase_order_id" for f in assessment.findings))
        final = correct
        final_validation, _ = validate_workflow_output(source, final)
        resolved = resolve_assessment(assessment, initial, final, ground_workflow_output(source, final), final_validation=final_validation, reviewer_action="restored source PO")
        po_finding = next(f for f in resolved.findings if f.affected_field == "purchase_order_id")
        self.assertEqual(po_finding.resolution_status, "remediated")
        self.assertEqual(po_finding.reviewer_action, "restored source PO")

    def test_document_normalization_equates_numeric_types_and_key_order(self):
        left = [{"shipment_quantity": "5", "purchase_order_id": "0005", "nested": {"amount": "12.00", "z": 1}}]
        right = [{"nested": {"z": 1, "amount": 12}, "purchase_order_id": "0005", "shipment_quantity": 5}]
        self.assertTrue(documents_match(left, right))
        self.assertFalse(documents_match([{"shipment_quantity": 5}], [{"shipment_quantity": 6}]))
        self.assertFalse(documents_match([{"amount": "12.00"}], [{"amount": "12.01"}]))
        self.assertFalse(documents_match([{"shipment_quantity": "bad"}], [{"shipment_quantity": "bad"}]))
        self.assertFalse(documents_match([{"purchase_order_id": "0005"}], [{"purchase_order_id": "5"}]))

    def test_cohort_validation_distinguishes_zero_from_not_applicable(self):
        with self.assertRaisesRegex(ValidationError, "accepted and rejected"):
            OutcomeRecord(generated=10, submitted=10, reviewed=10, accepted=8, rejected=3)
        with self.assertRaisesRegex(ValidationError, "population"):
            OutcomeRecord(generated=0, accepted=1)
        manual = OutcomeRecord(generated=None, submitted=10, reviewed=10, accepted=8, rejected=2)
        self.assertIsNone(manual.generated)
        self.assertEqual(cost_per_accepted_outcome(Decimal("70"), manual)[0], Decimal("8.75"))
        zero = OutcomeRecord(generated=0, accepted=0)
        self.assertEqual(zero.generated, 0)
        self.assertIsNone(cost_per_accepted_outcome(Decimal("70"), zero)[0])

    def test_financial_exposure_uses_maximum_rollup_variance_without_overlap_sum(self):
        source = load_practice_invoices()["practice-001"]
        lines = (
            replace(source.line_items[0], amount=Decimal("130.00")),
            replace(source.line_items[0], description="second", amount=Decimal("140.00")),
        )
        discrepancy = replace(source, line_items=lines, subtotal=Decimal("260.00"), tax=Decimal("0.00"), total=Decimal("320.00"))
        evaluation = evaluate_invoice(discrepancy)
        exposure = calculate_financial_exposure(discrepancy, evaluation, unsafe_approval=True)
        self.assertEqual(evaluation.line_discrepancy_amount, Decimal("30.00"))
        self.assertEqual(evaluation.subtotal_variance, Decimal("20.00"))
        self.assertEqual(evaluation.arithmetic_variance, Decimal("80.00"))
        self.assertEqual(exposure.identified_discrepancy_amount, Decimal("80.00"))
        self.assertEqual(exposure.potential_exposure, Decimal("80.00"))

    def test_legacy_execution_request_positional_metadata_is_unchanged(self):
        request = ExecutionRequest("work", "run", "model", "prompt", None, "generate", 0.0, 100, {"format": "json"})
        self.assertEqual(request.metadata, {"format": "json"})
        self.assertIsNone(request.context_window)
        self.assertIsNone(request.seed)
        configured = replace(request, context_window=4096, seed=0)
        self.assertEqual(configured.context_window, 4096)
        self.assertEqual(configured.seed, 0)


if __name__ == "__main__":
    unittest.main()
