"""Development-only generation fixtures; no formal artifacts are persisted."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from synthetic_work_economics.experiments.invoice_processing import load_practice_invoices
from synthetic_work_economics.experiments.invoice_processing.contracts import contract_to_dict
from synthetic_work_economics.experiments.invoice_processing.evaluation_generation import (
    EvaluationRecipe,
    generate_development_fixture_population,
    validate_reference_completeness,
)
from synthetic_work_economics.experiments.invoice_processing.contracts import InvoiceInput, ReferenceAnswer


def _development_recipes() -> tuple[EvaluationRecipe, ...]:
    recipes: list[EvaluationRecipe] = []
    category_pairs = (("routine", 4), ("benign_discrepancy", 2), ("material_discrepancy", 2), ("exception", 4))
    for category, pair_count in category_pairs:
        for pair_index in range(pair_count):
            pair_key = f"fixture-pair-{category}-{pair_index}"
            for side in ("a", "b"):
                invoice_id = f"DEV-{category[:3].upper()}-{pair_index:02d}-{side}"
                if category == "exception":
                    total, amount, price, po, decision, reason = "1200.00", "1200.00", "1200.00", None, "Escalate", "BUSINESS_RULE_CONFLICT"
                elif category == "material_discrepancy":
                    total, amount, price, po, decision, reason = "115.00", "115.00", "100.00", None, "Escalate", "ARITHMETIC_DISCREPANCY"
                else:
                    total, amount, price, po, decision, reason = "100.00", "100.00", "100.00", None, "Accept", None
                source = {
                    "schema_version": "1.0", "case_id": "development-placeholder",
                    "supplier": {"name": f"Development Supplier {category} {pair_index} {side}"},
                    "invoice_id": invoice_id, "invoice_date": "2026-12-01",
                    "due_date": None,
                    "line_items": [{"item_id": f"dev-{pair_index}-{side}", "description": "Synthetic fixture component", "quantity": "1", "unit_price": price, "amount": amount, "ordered_quantity": None, "shipment_quantity": None, "ambiguous": False}],
                    "subtotal": total, "tax": "0.00", "total": total, "currency": "USD", "purchase_order_id": po,
                    "supporting_documents": [],
                }
                applicability = "applicable" if category == "exception" else "waived"
                source_values = {
                    "supplier.name": source["supplier"]["name"], "invoice_id": invoice_id,
                    "invoice_date": source["invoice_date"], "due_date": None, "line_items": 1,
                    "line_items[0].description": "Synthetic fixture component", "line_items[0].quantity": "1",
                    "line_items[0].unit_price": price, "line_items[0].amount": amount,
                    "line_items[0].item_id": source["line_items"][0]["item_id"],
                    "line_items[0].ordered_quantity": None, "line_items[0].shipment_quantity": None,
                    "line_items[0].ambiguous": False,
                    "subtotal": total, "tax": "0.00", "total": total, "currency": "USD", "purchase_order_id": None,
                    "supporting_documents": [],
                }
                classifications = {
                    "due_date": {"classification": "conditionally_required", "applicability": "waived", "reason": "Development fixture has no due date."},
                    "purchase_order_id": {"classification": "conditionally_required", "applicability": applicability, **({"reason": "Development fixture PO applicability"} if applicability == "waived" else {})},
                    "supporting_documents": {"classification": "conditionally_required", "applicability": "waived", "reason": "Development fixture requires no supporting documents."},
                }
                reference = {
                    "schema_version": "1.0", "case_id": "development-reference-placeholder",
                    "expected_source_values": source_values,
                    "field_classifications": classifications,
                    "expected_validation_results": [],
                    "expected_business_rule_triggers": [reason] if reason else [],
                    "expected_primary_escalation_reason": reason,
                    "expected_secondary_escalation_reasons": [], "expected_disposition": decision,
                    "financial_attributes": {"invoice_total_value": total, "identified_discrepancy_amount": "15.00" if category == "material_discrepancy" else (None if category == "exception" else "0.00")},
                }
                severity = {"routine": "none", "benign_discrepancy": "low", "material_discrepancy": "high", "exception": "high"}[category]
                attrs = {
                    "category": category, "discrepancy_subtype": category,
                    "expected_disposition": decision, "invoice_total": Decimal(total),
                    "line_item_count": 1, "discrepancy_severity": severity,
                    "affected_field_count": 1 if category in {"material_discrepancy", "exception"} else 0,
                    "exception_complexity": "low" if category == "exception" else "none",
                    "financial_exposure": Decimal("15.00") if category == "material_discrepancy" else (None if category == "exception" else Decimal("0.00")),
                }
                recipes.append(EvaluationRecipe(pair_key, category, category, source, reference, attrs))
    return tuple(recipes)


def test_development_population_is_seed_reproducible_balanced_and_blinded():
    recipes = _development_recipes()
    first = generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
    repeated = generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
    changed = generate_development_fixture_population(recipes, development_seed=b"development-seed-0002")

    assert contract_to_dict(first.manifest) == contract_to_dict(repeated.manifest)
    assert [first.reviewer_material(item.case_id) for item in first.assignments] == [
        repeated.reviewer_material(item.case_id) for item in repeated.assignments
    ]
    assert first.manifest.workflow_assignment != changed.manifest.workflow_assignment or first.manifest.presentation_order != changed.manifest.presentation_order
    assert len(first.invoices) == len(first.references) == len(first.assignments) == 24
    assert {label: list(first.manifest.top_level_category.values()).count(label) for label in ("routine", "discrepancy_signals", "exceptions")} == {"routine": 8, "discrepancy_signals": 8, "exceptions": 8}
    assert {label: list(first.manifest.category.values()).count(label) for label in ("routine", "benign_discrepancy", "material_discrepancy", "exception")} == {"routine": 8, "benign_discrepancy": 4, "material_discrepancy": 4, "exception": 8}
    assert len(set(first.manifest.matching_relationships.values())) == 24
    assert [first.manifest.block_assignment[assignment.case_id] for assignment in first.assignments] == [first.manifest.block_assignment[item.case_id] for item in first.assignments]

    reviewer_json = str([first.reviewer_material(item.case_id) for item in first.assignments])
    assert "reference_answers" not in reviewer_json
    assert "seed_hex" not in reviewer_json
    assert "discrepancy_subtype" not in reviewer_json
    assert "expected_disposition" not in reviewer_json
    assert "matching_relationships" not in reviewer_json
    assert not list(load_practice_invoices()) == []
    for group in ("block-1", "block-2", "block-3", "block-4"):
        cases = [case_id for case_id, block in first.manifest.block_assignment.items() if block == group]
        assert len(cases) == 6
        outcomes = [first.references[case_id].expected_disposition.value for case_id in cases]
        assert outcomes.count("Accept") == outcomes.count("Escalate") == 3


def test_reference_completeness_checks_authored_values_independently():
    recipe = _development_recipes()[0]
    invoice = InvoiceInput.from_dict(recipe.source_invoice)
    reference = ReferenceAnswer.from_dict({**recipe.reference_answer, "case_id": "reference-check"})
    validate_reference_completeness(invoice, reference)

    missing = dict(recipe.reference_answer)
    missing["expected_source_values"] = dict(missing["expected_source_values"])
    del missing["expected_source_values"]["line_items[0].unit_price"]
    with pytest.raises(ValueError, match="source-value coverage mismatch"):
        validate_reference_completeness(invoice, ReferenceAnswer.from_dict({**missing, "case_id": "reference-check"}))

    unsupported = dict(recipe.reference_answer)
    unsupported["expected_source_values"] = dict(unsupported["expected_source_values"])
    unsupported["expected_source_values"]["purchase_order_id"] = "INVENTED-PO"
    with pytest.raises(ValueError, match="purchase_order_id"):
        validate_reference_completeness(invoice, ReferenceAnswer.from_dict({**unsupported, "case_id": "reference-check"}))
def test_duplicate_invoice_content_and_invoice_ids_are_rejected():
    recipes = list(_development_recipes())
    recipes[1] = replace(recipes[1], source_invoice=recipes[0].source_invoice)
    with pytest.raises(ValueError, match="duplicate normalized invoice content"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")

    recipes = list(_development_recipes())
    duplicate_source = dict(recipes[1].source_invoice)
    duplicate_source["invoice_id"] = recipes[0].source_invoice["invoice_id"]
    recipes[1] = replace(recipes[1], source_invoice=duplicate_source)
    with pytest.raises(ValueError, match="duplicate normalized invoice content|invoice identifiers"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")


def test_practice_overlap_impossible_pair_and_invalid_reference_are_rejected():
    recipes = list(_development_recipes())
    practice = load_practice_invoices()
    overlap_source = contract_to_dict(next(iter(practice.values())))
    overlap_source.pop("schema_version", None)
    recipes[0] = replace(recipes[0], source_invoice=overlap_source)
    with pytest.raises(ValueError, match="overlaps the authored practice population"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")

    recipes = list(_development_recipes())
    impossible_attrs = dict(recipes[1].matching_attributes)
    impossible_attrs["exception_complexity"] = "high"
    recipes[1] = replace(recipes[1], matching_attributes=impossible_attrs)
    with pytest.raises(ValueError, match="fails the configured matching criteria"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")

    recipes = list(_development_recipes())
    bad_reference = dict(recipes[0].reference_answer)
    bad_reference["expected_disposition"] = "Reject"
    recipes[0] = replace(recipes[0], reference_answer=bad_reference)
    with pytest.raises(ValueError, match="expected Disposition|is not a valid"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
