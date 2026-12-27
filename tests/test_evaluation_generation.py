"""Development-only generation fixtures; no formal artifacts are persisted."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from synthetic_work_economics.experiments.invoice_processing import load_practice_invoices
from synthetic_work_economics.experiments.invoice_processing.contracts import contract_to_dict
from synthetic_work_economics.experiments.invoice_processing.evaluation_generation import (
    EvaluationRecipe,
    generate_development_fixture_population,
    load_authored_recipe_file,
    validate_reference_completeness,
)
from synthetic_work_economics.experiments.invoice_processing.matching import matching_attributes_match
from synthetic_work_economics.experiments.invoice_processing.contracts import InvoiceInput, ReferenceAnswer


def _development_recipes() -> tuple[EvaluationRecipe, ...]:
    from synthetic_work_economics.experiments.invoice_processing.development_rehearsal import development_fixture_recipes
    return development_fixture_recipes()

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


def test_development_sources_are_category_neutral_and_benign_variation_is_substantive():
    recipes = _development_recipes()
    source_text = json.dumps([recipe.source_invoice for recipe in recipes]).lower()
    for cue in ("routine", "benign_discrepancy", "material_discrepancy", "exception", "accept", "escalate"):
        assert cue not in source_text
    benign = next(recipe for recipe in recipes if recipe.category == "benign_discrepancy")
    line = benign.source_invoice["line_items"][0]
    assert line["ordered_quantity"] == "8"
    assert line["shipment_quantity"] == "5"
    assert benign.source_invoice["supporting_documents"][0]["line_items"][0]["shipment_quantity"] == "5"
    assert benign.reference_answer["expected_disposition"] == "Accept"


def test_recipe_rejects_category_or_answer_cues_in_reviewer_visible_source():
    recipes = list(_development_recipes())
    source = dict(recipes[0].source_invoice)
    source["supplier"] = {"name": "Routine Office Supplier"}
    recipes[0] = replace(recipes[0], source_invoice=source)
    with pytest.raises(ValueError, match="category or answer cues"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
    recipes = list(_development_recipes())
    recipes[0] = replace(recipes[0], reviewer_facing_metadata={"case_label": "Escalate this invoice"})
    with pytest.raises(ValueError, match="category or answer cues"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
    recipes = list(_development_recipes())
    recipes[0] = replace(recipes[0], model_request_content="This is a material discrepancy.")
    with pytest.raises(ValueError, match="category or answer cues"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")


def test_material_recipe_requires_authored_discrepancy_exposure():
    recipes = list(_development_recipes())
    index = next(i for i, recipe in enumerate(recipes) if recipe.category == "material_discrepancy")
    incomplete_reference = dict(recipes[index].reference_answer)
    incomplete_reference["financial_attributes"] = dict(incomplete_reference["financial_attributes"])
    incomplete_reference["financial_attributes"].pop("identified_discrepancy_amount", None)
    recipes[index] = replace(recipes[index], reference_answer=incomplete_reference)
    with pytest.raises(ValueError, match="authored identified discrepancy amount"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")


def test_recipe_file_loader_only_parses_authored_material_without_generation(tmp_path):
    recipes = _development_recipes()
    path = tmp_path / "researcher-authored-development-recipes.json"
    path.write_text(json.dumps({"schema_version": "1.0", "recipes": [recipe.__dict__ for recipe in recipes]}, default=str), encoding="utf-8")
    loaded = load_authored_recipe_file(path)
    assert len(loaded) == 24
    assert loaded[0].source_invoice == recipes[0].source_invoice
    malformed = tmp_path / "malformed.json"
    malformed.write_text('{"schema_version":"1.0","recipes":[{"category":"routine"}]}', encoding="utf-8")
    with pytest.raises(ValueError, match="missing or unknown keys"):
        load_authored_recipe_file(malformed)


def test_matching_requires_exact_severity_complexity_and_distinguishes_unknown_from_zero():
    base = {"category": "routine", "discrepancy_severity": "none", "exception_complexity": "none", "invoice_total": Decimal("0"), "line_item_count": 1, "affected_field_count": 0, "financial_exposure": Decimal("0")}
    assert matching_attributes_match(base, dict(base))
    assert not matching_attributes_match(base, {**base, "discrepancy_severity": "low"})
    assert not matching_attributes_match(base, {**base, "exception_complexity": "low"})
    assert not matching_attributes_match(base, {**base, "invoice_total": None})
    assert not matching_attributes_match(base, {**base, "financial_exposure": None})
    unknown = {**base, "invoice_total": None, "financial_exposure": None}
    assert matching_attributes_match(unknown, dict(unknown))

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
    with pytest.raises(ValueError, match="deterministic tier|fails the configured matching criteria"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")

    recipes = list(_development_recipes())
    bad_reference = dict(recipes[0].reference_answer)
    bad_reference["expected_disposition"] = "Reject"
    recipes[0] = replace(recipes[0], reference_answer=bad_reference)
    with pytest.raises(ValueError, match="expected Disposition|is not a valid"):
        generate_development_fixture_population(recipes, development_seed=b"development-seed-0001")
