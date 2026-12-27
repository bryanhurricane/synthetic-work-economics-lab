"""Targeted remediation tests for Handoff 1 contracts and rules."""

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

from synthetic_work_economics.experiments.invoice_processing import (
    Applicability, Decision, EscalationReason, FieldClassification, FieldState,
    FinancialExposure, InvoiceInput, ReferenceAnswer, WorkflowOutput, Outcome,
    FIELD_REGISTRY, EventLog, DatasetManifest, calculate_financial_exposure, classify_disposition, validate_evaluation_manifest,
    contract_from_dict, contract_to_dict, evaluate_invoice,
)
from synthetic_work_economics.models import ValidationError

ROOT = Path(__file__).resolve().parents[1]


def invoice(**changes):
    data = {
        "case_id": "opaque-001", "supplier": {"name": "Acme"}, "invoice_id": "INV-1",
        "invoice_date": "2026-12-20", "line_items": [{"description": "Widget", "quantity": "2", "unit_price": "10.00", "amount": "20.00"}],
        "subtotal": "20.00", "tax": "4.00", "total": "24.00", "currency": "USD",
    }
    data.update(changes)
    return InvoiceInput.from_dict(data)


class InvoiceHandoff1RemediationTests(unittest.TestCase):
    def test_valid_invoice_accepts_and_rounds_line_extensions(self):
        result = evaluate_invoice(invoice(line_items=[{"description": "Widget", "quantity": "3", "unit_price": "0.333", "amount": "1.00"}], subtotal="1.00", tax="0.00", total="1.00"))
        self.assertEqual(result.decision, Decision.ACCEPT)
        self.assertEqual(result.calculated_subtotal, Decimal("1.00"))

    def test_malformed_records_fail_but_incomplete_invoices_are_evaluable(self):
        with self.assertRaises(ValidationError): invoice(invoice_date="20 December 2026")
        with self.assertRaises(ValidationError): invoice(total="1.001")
        incomplete = invoice(invoice_id=None, invoice_date=None, supplier={}, line_items=[], subtotal=None, tax=None, total=None, currency=None)
        result = evaluate_invoice(incomplete)
        self.assertEqual(result.primary_reason, EscalationReason.MISSING_REQUIRED_FIELD)
        self.assertIn("invoice_id", result.required_fields_missing)

    def test_incomplete_line_item_preserves_known_information_and_escalates(self):
        incomplete = invoice(line_items=[{"description": "Widget", "quantity": "1", "unit_price": "10.00", "amount": "10.00", "ambiguous": True}], subtotal="10.00", tax="0.00", total="10.00")
        result = evaluate_invoice(incomplete)
        self.assertEqual(result.primary_reason, EscalationReason.AMBIGUOUS_LINE_ITEM)
        self.assertEqual(incomplete.line_items[0].description, "Widget")

    def test_missing_material_line_item_fields_escalate_without_partial_calculation(self):
        for field_name in ("quantity", "unit_price", "amount"):
            line = {"description": "Widget", "quantity": "1", "unit_price": "10.00", "amount": "10.00"}
            line[field_name] = None
            result = evaluate_invoice(invoice(line_items=[line], subtotal="10.00", tax="0.00", total="10.00"))
            self.assertEqual(result.primary_reason, EscalationReason.MISSING_REQUIRED_FIELD)
            self.assertIn(f"line_items[0].{field_name}", result.required_fields_missing)
            self.assertIsNone(result.calculated_subtotal)

    def test_field_state_registry_and_case_waiver(self):
        self.assertIn("invoice_id", FIELD_REGISTRY)
        with self.assertRaises(ValidationError): FieldState(FieldClassification.CONDITIONALLY_REQUIRED, Applicability.WAIVED)
        state = FieldState(FieldClassification.REQUIRED, Applicability.APPLICABLE, extracted="INV-1", validated="INV-1")
        self.assertEqual(state.validated, "INV-1")
        with self.assertRaises(ValidationError): invoice(field_states={"not_a_field": state})

    def test_partial_shipment_reconciles_supported_quantity_and_amount(self):
        result = evaluate_invoice(invoice(
            line_items=[{"item_id": "A", "description": "Widget", "quantity": "3", "unit_price": "10.00", "amount": "30.00", "ordered_quantity": "5", "shipment_quantity": "3"}],
            subtotal="30.00", tax="0.00", total="30.00", supporting_documents=[{"type": "partial_shipment", "line_items": [{"item_id": "A", "shipment_quantity": "3"}]}],
        ))
        self.assertEqual(result.decision, Decision.ACCEPT)

    def test_overbilling_against_shipment_escalates_with_arithmetic_evidence(self):
        result = evaluate_invoice(invoice(
            line_items=[{"item_id": "A", "description": "Widget", "quantity": "5", "unit_price": "10.00", "amount": "50.00", "ordered_quantity": "5", "shipment_quantity": "3"}],
            subtotal="50.00", tax="0.00", total="50.00", supporting_documents=[{"type": "partial_shipment", "line_items": [{"item_id": "A", "shipment_quantity": "3"}]}],
        ))
        self.assertEqual(result.primary_reason, EscalationReason.ARITHMETIC_DISCREPANCY)
        self.assertEqual(result.quantity_discrepancy_amount, Decimal("20.00"))

    def test_missing_and_conflicting_shipment_documentation(self):
        missing = evaluate_invoice(invoice(line_items=[{"description": "Widget", "quantity": "3", "unit_price": "10.00", "amount": "30.00", "ordered_quantity": "5", "shipment_quantity": "3"}], subtotal="30.00", tax="0.00", total="30.00"))
        self.assertEqual(missing.primary_reason, EscalationReason.MISSING_DOCUMENTATION)
        conflicting = evaluate_invoice(invoice(line_items=[{"item_id": "A", "description": "Widget", "quantity": "3", "unit_price": "10.00", "amount": "30.00", "ordered_quantity": "5", "shipment_quantity": "3"}], subtotal="30.00", tax="0.00", total="30.00", supporting_documents=[{"type": "partial_shipment", "line_items": [{"item_id": "A", "shipment_quantity": "2"}]}]))
        self.assertIn(EscalationReason.FIELD_MISMATCH, conflicting.triggered_rules)

    def test_overlapping_partial_and_arithmetic_reasons_preserve_precedence(self):
        result = evaluate_invoice(invoice(line_items=[{"item_id": "A", "description": "Widget", "quantity": "5", "unit_price": "10.00", "amount": "51.00", "ordered_quantity": "5", "shipment_quantity": "3"}], subtotal="51.00", tax="0.00", total="51.00", supporting_documents=[{"type": "partial_shipment", "line_items": [{"item_id": "A", "shipment_quantity": "2"}]}]))
        self.assertEqual(result.primary_reason, EscalationReason.ARITHMETIC_DISCREPANCY)
        self.assertIn(EscalationReason.FIELD_MISMATCH, result.secondary_reasons)

    def test_purchase_order_threshold_and_material_reconciliation(self):
        low = [{"description": "Bulk widget", "quantity": "99.599", "unit_price": "10.00", "amount": "995.99"}]
        self.assertEqual(evaluate_invoice(invoice(line_items=low, subtotal="995.99", tax="4.00", total="999.99")).decision, Decision.ACCEPT)
        high = [{"description": "Bulk widget", "quantity": "99.6", "unit_price": "10.00", "amount": "996.00"}]
        result = evaluate_invoice(invoice(line_items=high, subtotal="996.00", tax="4.00", total="1000.00"))
        self.assertEqual(result.primary_reason, EscalationReason.BUSINESS_RULE_CONFLICT)

    def test_exposure_is_zero_for_correct_escalation_and_quantified_for_unsafe_approval(self):
        discrepancy = invoice(total="25.00")
        evaluation = evaluate_invoice(discrepancy)
        correct_escalation = calculate_financial_exposure(discrepancy, evaluation)
        self.assertEqual(correct_escalation.potential_exposure, Decimal("0.00"))
        unsafe = calculate_financial_exposure(discrepancy, evaluation, unsafe_approval=True)
        self.assertEqual(unsafe.potential_exposure, Decimal("1.00"))
        whole_invoice = calculate_financial_exposure(invoice(), evaluate_invoice(invoice()), unsafe_approval=True, exposure_scope="invoice_value")
        self.assertEqual(whole_invoice.potential_exposure, Decimal("24.00"))
        self.assertEqual(whole_invoice.downstream_detection_status, "unknown")

    def test_unknown_invoice_values_keep_exposure_unknown(self):
        incomplete = invoice(invoice_id=None, invoice_date=None, line_items=[], subtotal=None, tax=None, total=None, currency=None)
        exposure = calculate_financial_exposure(incomplete, evaluate_invoice(incomplete), unsafe_approval=True)
        self.assertIsNone(exposure.invoice_total_value)
        self.assertIsNone(exposure.identified_discrepancy_amount)
        self.assertIsNone(exposure.potential_exposure)

    def test_exposure_does_not_double_count_line_and_total_rollups(self):
        source = invoice(line_items=[{"description": "A", "quantity": "1", "unit_price": "10.00", "amount": "11.00"}, {"description": "B", "quantity": "1", "unit_price": "10.00", "amount": "12.00"}], subtotal="23.00", tax="0.00", total="23.00")
        evaluation = evaluate_invoice(source)
        self.assertEqual(evaluation.identified_discrepancy_amount, Decimal("3.00"))

    def test_exposure_face_value_is_an_upper_bound_but_identified_amount_is_preserved(self):
        source = invoice(line_items=[{"description": "A", "quantity": "1", "unit_price": "10.00", "amount": "100.00"}], subtotal="100.00", tax="0.00", total="1.00")
        evaluation = evaluate_invoice(source)
        exposure = calculate_financial_exposure(source, evaluation, unsafe_approval=True)
        self.assertEqual(exposure.identified_discrepancy_amount, Decimal("90.00"))
        self.assertEqual(exposure.potential_exposure, Decimal("1.00"))

    def test_event_and_manifest_integrity_constraints(self):
        with self.assertRaises(ValidationError): EventLog("opaque-001", "manual", "unknown", "2026-12-20T00:00:00Z")
        with self.assertRaises(ValidationError): EventLog("opaque-001", "manual", "input_received", "2026-12-20T00:00:00")
        with self.assertRaises(ValidationError): EventLog("opaque-001", "manual", "input_received", "2026-12-20T00:00:00Z", processing_duration_ms="-1")
        with self.assertRaises(ValidationError): FinancialExposure("opaque-001", "24.00", "1.00", "0.00", downstream_detection=True, downstream_detection_status="unknown")
        with self.assertRaises(ValidationError): DatasetManifest("practice", ("opaque-001", "opaque-002"), {"opaque-001": "routine", "opaque-002": "routine"}, {"opaque-001": {}, "opaque-002": {}}, {"opaque-001": "missing"}, {"opaque-001": "manual", "opaque-002": "manual"}, {"opaque-001": "block-1", "opaque-002": "block-1"}, {"opaque-001": 1, "opaque-002": 1}, {})

    def test_valid_evaluation_manifest_reuses_presentation_orders_per_block(self):
        categories = (("routine", 4), ("benign_discrepancy", 2), ("material_discrepancy", 2), ("exception", 4))
        case_ids = []
        category = {}; attrs = {}; relationships = {}; workflow = {}; block = {}; order = {}
        next_index = 0
        for category_name, pair_count in categories:
            for pair_index in range(pair_count):
                side = 0 if pair_index < pair_count // 2 else 1
                manual_block = "block-1" if side == 0 else "block-4"
                agent_block = "block-2" if side == 0 else "block-3"
                pair = (f"meta-{next_index:02d}", f"meta-{next_index + 1:02d}"); next_index += 2
                case_ids.extend(pair)
                category[pair[0]] = category_name; category[pair[1]] = category_name
                relationships[pair[0]] = pair[1]; relationships[pair[1]] = pair[0]
                severity = {"routine": "none", "benign_discrepancy": "low", "material_discrepancy": "high", "exception": "high"}[category_name]
                expected = "Accept" if category_name in {"routine", "benign_discrepancy"} else "Escalate"
                base_attrs = {"category": category_name, "discrepancy_subtype": category_name, "expected_disposition": expected, "invoice_total": Decimal("100"), "line_item_count": 1, "discrepancy_severity": severity, "affected_field_count": 0 if category_name == "routine" else 1, "exception_complexity": "low" if category_name == "exception" else "none", "financial_exposure": Decimal("0")}
                attrs[pair[0]] = dict(base_attrs); attrs[pair[1]] = dict(base_attrs)
                workflow[pair[0]] = "manual"; block[pair[0]] = manual_block
                workflow[pair[1]] = "agent-assisted"; block[pair[1]] = agent_block

        case_ids = tuple(case_ids)
        for block_id in ("block-1", "block-2", "block-3", "block-4"):
            group = [case_id for case_id in case_ids if block[case_id] == block_id]
            for position, case_id in enumerate(group, 1):
                order[case_id] = position
        manifest = DatasetManifest("metadata-only", case_ids, category, attrs, relationships, workflow, block, order, {"provenance": "synthetic test metadata only"})
        validate_evaluation_manifest(manifest)
        self.assertEqual(order["meta-00"], order["meta-01"])
        self.assertEqual(len(set(manifest.case_ids)), 24)
        self.assertEqual(len(set(manifest.matching_relationships.values())), 24)

        invalid_order = dict(order); invalid_order["meta-02"] = 1
        with self.assertRaises(ValidationError): DatasetManifest("metadata-only", case_ids, category, attrs, relationships, workflow, block, invalid_order, {})

        invalid_block = dict(block); invalid_block["meta-00"] = "block-2"
        invalid_workflow = dict(workflow); invalid_workflow["meta-00"] = "agent-assisted"
        with self.assertRaises(ValidationError): validate_evaluation_manifest(DatasetManifest("metadata-only", case_ids, category, attrs, relationships, invalid_workflow, invalid_block, order, {}))
        missing_pair = dict(relationships); missing_pair.pop("meta-00")
        with self.assertRaises(ValidationError): validate_evaluation_manifest(DatasetManifest("metadata-only", case_ids, category, attrs, missing_pair, workflow, block, order, {}))
        missing_assignment = dict(workflow); missing_assignment.pop("meta-00")
        with self.assertRaises(ValidationError): validate_evaluation_manifest(DatasetManifest("metadata-only", case_ids, category, attrs, relationships, missing_assignment, block, order, {}))
        with self.assertRaises(ValidationError): validate_evaluation_manifest(DatasetManifest("metadata-only", (*case_ids[:-1], case_ids[0]), category, attrs, relationships, workflow, block, order, {}))
        wrong_outcome = {case_id: dict(value) for case_id, value in attrs.items()}; wrong_outcome["meta-00"]["expected_disposition"] = "Escalate"
        with self.assertRaises(ValidationError): validate_evaluation_manifest(DatasetManifest("metadata-only", case_ids, category, wrong_outcome, relationships, workflow, block, order, {}))

    def test_disposition_only_classification_has_safeguards(self):
        reference = ReferenceAnswer("opaque-001", {"invoice_id": "INV-1"}, {}, (), (), None, (), Decision.ACCEPT, {})
        accepted_with_wrong_field = WorkflowOutput("opaque-001", "manual", {}, (), (), Decision.ACCEPT)
        self.assertEqual(classify_disposition(reference, accepted_with_wrong_field), Outcome.CORRECTLY_ACCEPTED)
        with self.assertRaises(ValueError): classify_disposition(ReferenceAnswer("other", {}, {}, (), (), None, (), Decision.ACCEPT, {}), accepted_with_wrong_field)

    def test_all_six_contracts_validate_and_round_trip(self):
        field = FieldState(FieldClassification.REQUIRED, Applicability.APPLICABLE, extracted="INV-1", validated="INV-1")
        values = {
            "invoice_input": invoice(field_states={"invoice_id": field}),
            "workflow_output": WorkflowOutput("opaque-001", "manual", {"invoice_id": field}, (), (), Decision.ACCEPT),
            "reference_answer": ReferenceAnswer("opaque-001", {"invoice_id": "INV-1"}, {"invoice_id": field}, (), (), None, (), Decision.ACCEPT, {}),
            "event_log": EventLog("opaque-001", "manual", "input_received", "2026-12-20T00:00:00Z", processing_duration_ms="1.25", input_tokens=2),
            "dataset_manifest": DatasetManifest("practice", ("opaque-001",), {"opaque-001": "routine"}, {"opaque-001": {}}, {}, {"opaque-001": "manual"}, {"opaque-001": "block-1"}, {"opaque-001": 1}, {}),
            "financial_exposure": FinancialExposure("opaque-001", "24.00", "1.00", "0.00"),
        }
        for kind, value in values.items():
            payload = contract_to_dict(value)
            self.assertEqual(payload["schema_version"], "1.0")
            restored = contract_from_dict(kind, payload)
            self.assertEqual(contract_to_dict(restored), payload)

    def test_actual_draft_2020_12_validation_rejects_unknown_properties_and_resolves_field_state(self):
        schema_root = ROOT / "schemas"
        field_schema = json.loads((schema_root / "field-state.json").read_text())
        resources = [(field_schema["$id"], Resource.from_contents(field_schema))]
        for path in schema_root.glob("*.schema.json"):
            schema = json.loads(path.read_text())
            Draft202012Validator.check_schema(schema)
            resources.append((schema["$id"], Resource.from_contents(schema)))
        registry = Registry().with_resources(resources)
        valid = contract_to_dict(invoice(field_states={"invoice_id": FieldState(FieldClassification.REQUIRED, Applicability.APPLICABLE, extracted="INV-1")}))
        instances = {"invoice-input": valid,
            "workflow-output": contract_to_dict(WorkflowOutput("opaque-001", "manual", {}, (), (), Decision.ACCEPT)),
            "reference-answer": contract_to_dict(ReferenceAnswer("opaque-001", {}, {}, (), (), None, (), Decision.ACCEPT, {})),
            "event-log": contract_to_dict(EventLog("opaque-001", "manual", "input_received", "2026-12-20T00:00:00Z")),
            "dataset-manifest": contract_to_dict(DatasetManifest("practice", ("opaque-001",), {"opaque-001": "routine"}, {"opaque-001": {}}, {}, {"opaque-001": "manual"}, {"opaque-001": "block-1"}, {"opaque-001": 1}, {})),
            "financial-exposure": contract_to_dict(FinancialExposure("opaque-001", "24.00", "1.00", "0.00")),}
        for name, instance in instances.items():
            schema = json.loads((schema_root / f"{name}.schema.json").read_text())
            Draft202012Validator(schema, registry=registry, format_checker=FormatChecker()).validate(instance)
        invoice_schema = json.loads((schema_root / "invoice-input.schema.json").read_text())
        invalid = dict(valid); invalid["unknown"] = True
        with self.assertRaises(Exception): Draft202012Validator(invoice_schema, registry=registry).validate(invalid)


if __name__ == "__main__":
    unittest.main()
