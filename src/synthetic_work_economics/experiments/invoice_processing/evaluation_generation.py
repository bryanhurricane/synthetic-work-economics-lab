"""Gated generation, matching, allocation, and blinding primitives.

This module contains no evaluation recipes or evaluation data. A future
researcher-approved recipe set is required to generate a protected population.
The development entry point accepts explicit test-only seeds and returns
in-memory objects; it never writes artifacts or prints the seed.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import secrets
import random
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Sequence

from .contracts import (
    DatasetManifest,
    InvoiceInput,
    ReferenceAnswer,
    contract_to_dict,
    validate_evaluation_manifest,
)
from .integrity import canonical_json_bytes, sha256_commitment
from .matching import deterministic_match, matching_attributes_match
from .practice import load_practice_invoices
from .grounding import documents_match

GENERATOR_VERSION = "swe-evaluation-generator-1"
CATEGORY_PAIR_COUNTS = {
    "routine": 4,
    "benign_discrepancy": 2,
    "material_discrepancy": 2,
    "exception": 4,
}
BLOCK_WORKFLOWS = {
    "block-1": "manual",
    "block-2": "agent-assisted",
    "block-3": "agent-assisted",
    "block-4": "manual",
}
OPERATIONAL_TO_TOP_LEVEL = {
    "routine": "routine",
    "benign_discrepancy": "discrepancy_signals",
    "material_discrepancy": "discrepancy_signals",
    "exception": "exceptions",
}


@dataclass(frozen=True)
class EvaluationRecipe:
    """One independently authored source/reference case and its pair key.

    The reference answer is supplied by the researcher and is never created
    from a model output or inferred from the source by this generator.
    ``pair_key`` is protected metadata and is omitted from reviewer material.
    """

    pair_key: str
    category: str
    discrepancy_subtype: str
    source_invoice: Mapping[str, Any]
    reference_answer: Mapping[str, Any]
    matching_attributes: Mapping[str, Any]


@dataclass(frozen=True)
class ReviewerAssignment:
    case_id: str
    workflow_id: str
    block_id: str
    presentation_position: int


@dataclass(frozen=True)
class CommitmentMetadata:
    algorithm: str
    reference_sha256: str
    canonical_size: int
    source_sha256: str
    assignment_sha256: str
    manifest_sha256: str
    frozen_configuration_sha256: str
    generator_version: str


@dataclass(frozen=True)
class GeneratedPopulation:
    """In-memory result. Persist only through the protected evaluation store."""

    dataset_id: str
    seed_hex: str
    invoices: Mapping[str, InvoiceInput]
    references: Mapping[str, ReferenceAnswer]
    manifest: DatasetManifest
    assignments: tuple[ReviewerAssignment, ...]
    commitment: CommitmentMetadata
    artifact_class: str = "development_fixture"

    def _reviewer_artifact(self) -> dict[str, Any]:
        """Build the protected, all-case reviewer artifact for storage only."""
        cases = []
        for assignment in sorted(self.assignments, key=lambda item: (item.block_id, item.presentation_position)):
            cases.append({
                "artifact_class": self.artifact_class,
                "case_id": assignment.case_id,
                "workflow_id": assignment.workflow_id,
                "block_id": assignment.block_id,
                "presentation_position": assignment.presentation_position,
                "invoice": contract_to_dict(self.invoices[assignment.case_id]),
            })
        return {"dataset_id": self.dataset_id, "cases": cases}

    def reviewer_material(self, case_id: str) -> dict[str, Any]:
        """Return a single assigned case; never return future cases as a bundle."""
        for item in self._reviewer_artifact()["cases"]:
            if item["case_id"] == case_id:
                return item
        raise KeyError(case_id)

    def protected_bundle(self) -> dict[str, Any]:
        """Return seed, answers and protected assignment metadata for local storage."""
        return {
            "dataset_id": self.dataset_id,
            "artifact_class": self.artifact_class,
            "seed_hex": self.seed_hex,
            "manifest": contract_to_dict(self.manifest),
            "reference_answers": {case_id: contract_to_dict(self.references[case_id]) for case_id in sorted(self.references)},
            "commitment": self.commitment.__dict__,
        }


def _content_fingerprint(invoice: InvoiceInput) -> str:
    value = contract_to_dict(invoice)
    value.pop("case_id", None)
    value.pop("invoice_id", None)
    value.pop("schema_version", None)
    return sha256_commitment(value)


def _recipe_fingerprint(payload: Mapping[str, Any]) -> str:
    value = copy.deepcopy(dict(payload))
    value.pop("case_id", None)
    value.pop("invoice_id", None)
    value.pop("schema_version", None)
    return sha256_commitment(value)


def _seeded_case_id(seed: bytes, ordinal: int) -> str:
    opaque = hmac.new(seed, f"case:{ordinal}".encode("ascii"), hashlib.sha256).hexdigest()[:20]
    return f"case-{opaque}"


def _validate_recipes(recipes: Sequence[EvaluationRecipe], practice_fingerprints: set[str]) -> None:
    if len(recipes) != 24:
        raise ValueError("a generated population requires exactly 24 authored recipes")
    if any(not recipe.pair_key or not recipe.discrepancy_subtype for recipe in recipes):
        raise ValueError("every recipe requires protected pair and discrepancy-subtype metadata")
    if any(recipe.category not in CATEGORY_PAIR_COUNTS for recipe in recipes):
        raise ValueError("recipe contains an unknown protocol category")
    if {category: sum(recipe.category == category for recipe in recipes) for category in CATEGORY_PAIR_COUNTS} != {
        category: pair_count * 2 for category, pair_count in CATEGORY_PAIR_COUNTS.items()
    }:
        raise ValueError("recipe category totals do not match the 24-case protocol")
    pair_groups: dict[str, list[EvaluationRecipe]] = {}
    for recipe in recipes:
        pair_groups.setdefault(recipe.pair_key, []).append(recipe)
    if len(pair_groups) != 12 or any(len(items) != 2 for items in pair_groups.values()):
        raise ValueError("recipes must define exactly 12 pairs of two cases")
    fingerprints: set[str] = set()
    invoice_ids: set[str] = set()
    for recipe in recipes:
        fingerprint = _recipe_fingerprint(recipe.source_invoice)
        if fingerprint in fingerprints:
            raise ValueError("duplicate normalized invoice content is not permitted")
        if fingerprint in practice_fingerprints:
            raise ValueError("evaluation recipe overlaps the authored practice population")
        fingerprints.add(fingerprint)
        invoice_id = recipe.source_invoice.get("invoice_id")
        if not isinstance(invoice_id, str) or not invoice_id.strip() or invoice_id in invoice_ids:
            raise ValueError("recipe invoice identifiers must be present and unique")
        invoice_ids.add(invoice_id)
        if recipe.matching_attributes.get("category") != recipe.category:
            raise ValueError("recipe category and matching metadata disagree")
        if recipe.matching_attributes.get("discrepancy_subtype") != recipe.discrepancy_subtype:
            raise ValueError("recipe discrepancy subtype and matching metadata disagree")
        invoice = InvoiceInput.from_dict(recipe.source_invoice)
        reference = ReferenceAnswer.from_dict({**dict(recipe.reference_answer), "case_id": "reference-completeness-check"})
        validate_reference_completeness(invoice, reference)
    for pair_key, pair in pair_groups.items():
        left, right = pair
        if left.category != right.category or left.discrepancy_subtype != right.discrepancy_subtype:
            raise ValueError(f"matched recipe {pair_key!r} has inconsistent category or subtype")
        left_ref = ReferenceAnswer.from_dict({**dict(left.reference_answer), "case_id": "dev-reference-left"})
        right_ref = ReferenceAnswer.from_dict({**dict(right.reference_answer), "case_id": "dev-reference-right"})
        left_attrs = dict(left.matching_attributes)
        right_attrs = dict(right.matching_attributes)
        if left_attrs.get("expected_disposition") != left_ref.expected_disposition.value or right_attrs.get("expected_disposition") != right_ref.expected_disposition.value:
            raise ValueError("matching metadata disposition must agree with its independently authored reference")
        if left_ref.expected_disposition != right_ref.expected_disposition:
            raise ValueError("matched cases must share expected disposition")
        for attrs in (left_attrs, right_attrs):
            for key in ("invoice_total", "financial_exposure"):
                if attrs.get(key) is not None:
                    attrs[key] = Decimal(str(attrs[key]))
        if not matching_attributes_match(left_attrs, right_attrs):
            raise ValueError(f"matched recipe {pair_key!r} fails the configured matching criteria")


def validate_reference_completeness(invoice: InvoiceInput, reference: ReferenceAnswer) -> None:
    """Independently require authored references to cover every source field.

    This checks source/reference parity only; it does not author or repair a
    reference. Numeric and supporting-document equivalence follows the same
    documented normalization used by source-grounding comparisons.
    """
    expected: dict[str, Any] = {
        "supplier.name": invoice.supplier.get("name"),
        "invoice_id": invoice.invoice_id,
        "invoice_date": invoice.invoice_date,
        "due_date": invoice.due_date,
        "line_items": len(invoice.line_items),
        "subtotal": invoice.subtotal,
        "tax": invoice.tax,
        "total": invoice.total,
        "currency": invoice.currency,
        "purchase_order_id": invoice.purchase_order_id,
        "supporting_documents": list(invoice.supporting_documents),
    }
    for index, line in enumerate(invoice.line_items):
        prefix = f"line_items[{index}]"
        for field_name in ("description", "quantity", "unit_price", "amount", "item_id", "ordered_quantity", "shipment_quantity", "ambiguous"):
            expected[f"{prefix}.{field_name}"] = getattr(line, field_name)
    actual = reference.expected_source_values
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing or extra:
        raise ValueError(f"reference source-value coverage mismatch; missing={missing}, extra={extra}")
    for name, source_value in expected.items():
        reference_value = actual[name]
        if name == "supporting_documents":
            matches = documents_match(source_value, reference_value)
        elif name in {"subtotal", "tax", "total"} or name.endswith((".quantity", ".unit_price", ".amount", ".ordered_quantity", ".shipment_quantity")):
            try:
                matches = (None if source_value is None else Decimal(str(source_value))) == (None if reference_value is None else Decimal(str(reference_value)))
            except Exception:
                matches = False
        else:
            matches = source_value == reference_value
        if not matches:
            raise ValueError(f"reference value for {name!r} does not match independently authored source expectation")
    for conditional in ("due_date", "purchase_order_id", "supporting_documents"):
        state = reference.field_classifications.get(conditional)
        if state is None or state.classification.value != "conditionally_required":
            raise ValueError(f"reference must explicitly classify conditional applicability for {conditional}")
        source_value = expected[conditional]
        source_present = source_value is not None and source_value != [] and source_value != ""
        if source_present and state.applicability.value != "applicable":
            raise ValueError(f"reference cannot waive source-present conditional field {conditional}")


def _generate_population(
    recipes: Sequence[EvaluationRecipe],
    seed: bytes,
    *,
    frozen_configuration_sha256: str,
    practice_fingerprints: set[str],
    artifact_class: str,
) -> GeneratedPopulation:
    if artifact_class not in {"formal_evaluation", "development_fixture"}:
        raise ValueError("unknown population artifact class")
    if len(seed) < 16:
        raise ValueError("generator seed must contain at least 128 bits")
    if not frozen_configuration_sha256:
        raise ValueError("a frozen configuration fingerprint is required")
    _validate_recipes(recipes, practice_fingerprints)
    rng = random.Random(seed)
    ordered_recipes = list(recipes)
    rng.shuffle(ordered_recipes)

    invoices: dict[str, InvoiceInput] = {}
    references: dict[str, ReferenceAnswer] = {}
    categories: dict[str, str] = {}
    attributes: dict[str, dict[str, Any]] = {}
    by_pair: dict[str, list[str]] = {}
    for ordinal, recipe in enumerate(ordered_recipes):
        case_id = _seeded_case_id(seed, ordinal)
        source = copy.deepcopy(dict(recipe.source_invoice))
        source["case_id"] = case_id
        invoice = InvoiceInput.from_dict(source)
        reference_payload = copy.deepcopy(dict(recipe.reference_answer))
        reference_payload["case_id"] = case_id
        reference = ReferenceAnswer.from_dict(reference_payload)
        if _content_fingerprint(invoice) in practice_fingerprints:
            raise ValueError("materialized invoice overlaps the authored practice population")
        if case_id in invoices:
            raise ValueError("opaque identifier collision")
        if attributes_for_reference := recipe.matching_attributes.get("expected_disposition"):
            if attributes_for_reference != reference.expected_disposition.value:
                raise ValueError("materialized reference conflicts with protected matching outcome")
        invoices[case_id] = invoice
        references[case_id] = reference
        categories[case_id] = recipe.category
        attributes[case_id] = copy.deepcopy(dict(recipe.matching_attributes))
        attributes[case_id]["category"] = recipe.category
        attributes[case_id]["discrepancy_subtype"] = recipe.discrepancy_subtype
        attributes[case_id]["expected_disposition"] = reference.expected_disposition.value
        by_pair.setdefault(recipe.pair_key, []).append(case_id)

    # Recipe pairing is retained as protected provenance; the established
    # deterministic matcher independently validates the final two arms below.
    if any(len(case_ids) != 2 for case_ids in by_pair.values()):
        raise ValueError("materialized recipe pair is incomplete")
    matching_relationships: dict[str, str] = {}
    for pair_case_ids in by_pair.values():
        left, right = pair_case_ids
        matching_relationships[left] = right
        matching_relationships[right] = left

    manual_ids: list[str] = []
    agent_ids: list[str] = []
    for pair_case_ids in by_pair.values():
        first, second = pair_case_ids
        if rng.randrange(2):
            first, second = second, first
        manual_ids.append(first)
        agent_ids.append(second)
    manual_attrs = {case_id: attributes[case_id] for case_id in manual_ids}
    agent_attrs = {case_id: attributes[case_id] for case_id in agent_ids}
    deterministic_pairs = deterministic_match(manual_attrs, agent_attrs)
    if len(deterministic_pairs) != 12:
        raise ValueError("deterministic matching did not produce 12 complete pairs")
    matching_relationships = {}
    for manual_id, agent_id in deterministic_pairs:
        if categories[manual_id] != categories[agent_id]:
            raise ValueError("deterministic match crossed protocol categories")
        matching_relationships[manual_id] = agent_id
        matching_relationships[agent_id] = manual_id

    block_assignment: dict[str, str] = {}
    workflow_assignment = {**{case_id: "manual" for case_id in manual_ids}, **{case_id: "agent-assisted" for case_id in agent_ids}}
    for workflow_id, block_pair in (("manual", ("block-1", "block-4")), ("agent-assisted", ("block-2", "block-3"))):
        for category in CATEGORY_PAIR_COUNTS:
            selected = [case_id for case_id in (manual_ids if workflow_id == "manual" else agent_ids) if categories[case_id] == category]
            rng.shuffle(selected)
            if len(selected) != CATEGORY_PAIR_COUNTS[category]:
                raise ValueError("workflow category counts are invalid")
            half = len(selected) // 2
            for case_id in selected[:half]:
                block_assignment[case_id] = block_pair[0]
            for case_id in selected[half:]:
                block_assignment[case_id] = block_pair[1]

    presentation_order: dict[str, int] = {}
    for block_id in BLOCK_WORKFLOWS:
        block_ids = [case_id for case_id in invoices if block_assignment[case_id] == block_id]
        rng.shuffle(block_ids)
        for position, case_id in enumerate(block_ids, 1):
            presentation_order[case_id] = position

    manifest = DatasetManifest(
        dataset_id="dataset-" + hmac.new(seed, b"dataset", hashlib.sha256).hexdigest()[:20],
        case_ids=tuple(invoices), category=categories, matching_attributes=attributes,
        matching_relationships=matching_relationships, workflow_assignment=workflow_assignment,
        block_assignment=block_assignment, presentation_order=presentation_order,
        generation_metadata={
            "generator_version": GENERATOR_VERSION,
            "category_hierarchy_version": "three-top-level-four-operational-v1",
            "artifact_class": artifact_class,
            "seed_sha256": hashlib.sha256(seed).hexdigest(),
            "frozen_configuration_sha256": frozen_configuration_sha256,
            "matching_policy_status": "requires_approved_freeze",
        },
        top_level_category={case_id: OPERATIONAL_TO_TOP_LEVEL[category] for case_id, category in categories.items()},
    )
    validate_evaluation_manifest(manifest)
    assignments = tuple(
        ReviewerAssignment(case_id, workflow_assignment[case_id], block_assignment[case_id], presentation_order[case_id])
        for case_id in invoices
    )
    reference_payload = {case_id: contract_to_dict(references[case_id]) for case_id in sorted(references)}
    reviewer_payload = {
        case_id: {"workflow_id": workflow_assignment[case_id], "block_id": block_assignment[case_id], "presentation_position": presentation_order[case_id], "invoice": contract_to_dict(invoices[case_id])}
        for case_id in sorted(invoices)
    }
    reference_bytes = canonical_json_bytes(reference_payload)
    manifest_payload = contract_to_dict(manifest)
    commitment = CommitmentMetadata(
        algorithm="SHA-256 over canonical UTF-8 JSON",
        reference_sha256=hashlib.sha256(reference_bytes).hexdigest(),
        canonical_size=len(reference_bytes),
        source_sha256=sha256_commitment({case_id: contract_to_dict(invoices[case_id]) for case_id in sorted(invoices)}),
        assignment_sha256=sha256_commitment(reviewer_payload),
        manifest_sha256=sha256_commitment(manifest_payload),
        frozen_configuration_sha256=frozen_configuration_sha256,
        generator_version=GENERATOR_VERSION,
    )
    return GeneratedPopulation(manifest.dataset_id, seed.hex(), invoices, references, manifest, assignments, commitment, artifact_class)


def generate_authorized_population(
    recipes: Sequence[EvaluationRecipe],
    *,
    lifecycle,
    actor: str,
    practice_invoices: Mapping[str, InvoiceInput] | None = None,
) -> GeneratedPopulation:
    """Generate one population using a newly generated internal 256-bit seed.

    Call only from a verified frozen-and-approved lifecycle transition. This
    function does not persist, print, or publish any artifact by itself.
    """
    from .evaluation_lifecycle import LifecycleError, LifecycleStage

    if lifecycle.run_kind != "formal_evaluation":
        raise LifecycleError("formal generation cannot run under a development-fixture lifecycle")
    if lifecycle.stage != LifecycleStage.FROZEN.value or lifecycle.readiness_issues():
        raise LifecycleError("formal generation requires a researcher-approved frozen lifecycle")
    if not lifecycle.frozen_configuration_sha256:
        raise LifecycleError("formal generation requires a frozen configuration fingerprint")
    if not isinstance(actor, str) or not actor.strip():
        raise LifecycleError("formal generation requires an identified researcher")
    practices = practice_invoices if practice_invoices is not None else load_practice_invoices()
    practice_fingerprints = {_content_fingerprint(invoice) for invoice in practices.values()}
    return _generate_population(
        recipes, secrets.token_bytes(32), frozen_configuration_sha256=lifecycle.frozen_configuration_sha256,
        practice_fingerprints=practice_fingerprints,
        artifact_class="formal_evaluation",
    )


def generate_development_fixture_population(
    recipes: Sequence[EvaluationRecipe],
    *,
    development_seed: bytes,
    frozen_configuration_sha256: str = "development-fixture-only",
    practice_invoices: Mapping[str, InvoiceInput] | None = None,
) -> GeneratedPopulation:
    """Build an in-memory development fixture; never persist or use as an evaluation.

    The explicit seed is deliberately accepted only by this clearly named test
    helper so reproducibility tests cannot accidentally specify the formal seed.
    """
    practices = practice_invoices if practice_invoices is not None else load_practice_invoices()
    practice_fingerprints = {_content_fingerprint(invoice) for invoice in practices.values()}
    return _generate_population(
        recipes, development_seed, frozen_configuration_sha256=frozen_configuration_sha256,
        practice_fingerprints=practice_fingerprints,
        artifact_class="development_fixture",
    )
