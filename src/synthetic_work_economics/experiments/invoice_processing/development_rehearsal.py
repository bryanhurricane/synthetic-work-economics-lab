"""Explicitly non-research development fixtures for UI lifecycle rehearsal.

This module has no formal evaluation recipes. Its fixed seed and authored
answers are deliberately marked as development fixtures and are rejected by a
formal lifecycle run.
"""

from __future__ import annotations

import hashlib
from decimal import Decimal
from typing import Any

from .evaluation_generation import EvaluationRecipe, generate_development_fixture_population
from .evaluation_lifecycle import EvaluationCoordinator, EvaluationLifecycle, RESEARCH_DECISIONS, LifecycleError, LifecycleStage
from .ollama_workflow import SYSTEM_PROMPT
from synthetic_work_economics.models import ModelIdentity


def development_fixture_recipes() -> tuple[EvaluationRecipe, ...]:
    recipes: list[EvaluationRecipe] = []
    category_pairs = (("routine", 4), ("benign_discrepancy", 2), ("material_discrepancy", 2), ("exception", 4))
    for category, pair_count in category_pairs:
        for pair_index in range(pair_count):
            for side in ("a", "b"):
                invoice_id = f"INV-{len(recipes) // 2 + 1:02d}{'A' if side == 'a' else 'B'}-2026"
                if category == "exception":
                    total, amount, price, quantity, decision, reason = "1200.00", "1200.00", "1200.00", "1", "Escalate", "BUSINESS_RULE_CONFLICT"
                elif category == "material_discrepancy":
                    total, amount, price, quantity, decision, reason = "115.00", "115.00", "100.00", "1", "Escalate", "ARITHMETIC_DISCREPANCY"
                elif category == "benign_discrepancy":
                    total, amount, price, quantity, decision, reason = "120.00", "120.00", "24.00", "5", "Accept", None
                else:
                    total, amount, price, quantity, decision, reason = "100.00", "100.00", "100.00", "1", "Accept", None
                item_id = f"item-{len(recipes) // 2 + 1:02d}"
                documents = ([{"type": "partial_shipment", "line_items": [{"item_id": item_id, "shipment_quantity": "5"}]}]
                             if category == "benign_discrepancy" else [])
                ordered_quantity = "8" if category == "benign_discrepancy" else None
                shipment_quantity = "5" if category == "benign_discrepancy" else None
                source = {
                    "schema_version": "1.0", "case_id": "development-placeholder",
                    "supplier": {"name": f"Northwind Office Supply {len(recipes) // 2 + 1:02d}"},
                    "invoice_id": invoice_id, "invoice_date": "2026-12-01" if side == "a" else "2026-12-02", "due_date": None,
                    "line_items": [{"item_id": item_id, "description": "Office supply component", "quantity": quantity, "unit_price": price, "amount": amount, "ordered_quantity": ordered_quantity, "shipment_quantity": shipment_quantity, "ambiguous": False}],
                    "subtotal": total, "tax": "0.00", "total": total, "currency": "USD", "purchase_order_id": None,
                    "supporting_documents": documents,
                }
                applicable = category == "exception"
                values = {
                    "supplier.name": source["supplier"]["name"], "invoice_id": invoice_id,
                    "invoice_date": source["invoice_date"], "due_date": None, "line_items": 1,
                    "line_items[0].description": "Office supply component", "line_items[0].quantity": quantity,
                    "line_items[0].unit_price": price, "line_items[0].amount": amount,
                    "line_items[0].item_id": item_id,
                    "line_items[0].ordered_quantity": ordered_quantity, "line_items[0].shipment_quantity": shipment_quantity,
                    "line_items[0].ambiguous": False, "subtotal": total, "tax": "0.00", "total": total,
                    "currency": "USD", "purchase_order_id": None, "supporting_documents": documents,
                }
                classifications = {
                    "due_date": {"classification": "conditionally_required", "applicability": "waived", "reason": "No due date in development source."},
                    "purchase_order_id": {"classification": "conditionally_required", "applicability": "applicable" if applicable else "waived", **({} if applicable else {"reason": "Below development PO threshold."})},
                    "supporting_documents": {"classification": "conditionally_required", "applicability": "applicable" if category == "benign_discrepancy" else "waived", **({} if category == "benign_discrepancy" else {"reason": "No supporting-document rule in development fixture."})},
                }
                reference = {
                    "schema_version": "1.0", "case_id": "development-reference-placeholder",
                    "expected_source_values": values, "field_classifications": classifications,
                    "expected_validation_results": [], "expected_business_rule_triggers": [reason] if reason else [],
                    "expected_primary_escalation_reason": reason, "expected_secondary_escalation_reasons": [],
                    "expected_disposition": decision,
                    "financial_attributes": {"invoice_total_value": total, "identified_discrepancy_amount": "15.00" if category == "material_discrepancy" else (None if category == "exception" else "0.00")},
                }
                severity = {"routine": "none", "benign_discrepancy": "low", "material_discrepancy": "high", "exception": "high"}[category]
                attributes = {
                    "category": category, "discrepancy_subtype": category, "expected_disposition": decision,
                    "invoice_total": Decimal(total), "line_item_count": 1, "discrepancy_severity": severity,
                    "affected_field_count": 1 if category in {"material_discrepancy", "exception"} else 0,
                    "exception_complexity": "low" if category == "exception" else "none",
                    "financial_exposure": Decimal("15.00") if category == "material_discrepancy" else (None if category == "exception" else Decimal("0.00")),
                }
                recipes.append(EvaluationRecipe(f"fixture-pair-{category}-{pair_index}", category, category, source, reference, attributes))
    return tuple(recipes)


def _development_configuration(
    model_identity: ModelIdentity | None = None,
    replacement_identities: tuple[ModelIdentity, ...] = (),
    requested_settings: dict[str, Any] | None = None,
    economic_assumptions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    primary = model_identity or ModelIdentity("mock", "mock-development-model", digest="mock-development-digest", parameter_size="fixture", quantization="fixture")
    replacements = replacement_identities or (
        (ModelIdentity("mock", "mock-development-replacement", digest="mock-development-replacement-digest", parameter_size="fixture", quantization="fixture"),)
        if model_identity is None else ()
    )
    settings = requested_settings or {"temperature": 0, "num_predict": 1600, "timeout_seconds": 30, "context_window": None, "seed": None}
    return {
        "repository": {"commit": "a" * 40, "working_tree_clean": True},
        "application": {"version": "development-fixture-only"},
        "dependencies": {"lock_sha256": "b" * 64, "versions": {"purpose": "development fixture only"}},
        "workflow": {"version": "development-fixture"}, "business_rules": {"version": "development-fixture"},
        "field_registry": {"version": "development-fixture"}, "schemas": {"version": "development-fixture"},
        "prompt": {"sha256": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()}, "scoring": {"version": "development-fixture"},
        "behavioral_materiality": {"version": "development-fixture"}, "financial_exposure": {"version": "development-fixture"},
        "matching": {"status": "researcher_approved", "version": "development-fixture-only"},
        "generation": {"version": "development-fixture"}, "allocation": {"version": "development-fixture"},
        "model": {"identifier": primary.model_name, "digest": primary.digest, "quantization": primary.quantization, "parameter_size": primary.parameter_size, "provider": primary.provider, "approved_replacements": [{"identifier": item.model_name, "digest": item.digest} for item in replacements], "approved_replacement_digests": [item.digest for item in replacements]},
        "runtime": {"name": "mock-development-provider" if primary.provider == "mock" else "ollama", "version": "fixture" if primary.provider == "mock" else "observed only during execution"},
        "requested_inference_settings": dict(settings),
        "runtime_confirmed_settings": {"status": "unavailable", "settings": None},
        "retry_policy": {"max_attempts": 2, "max_retries": 1, "recovery_reasons": ["invalid_output", "timeout"]},
        "human_effort": {"status": "development fixture; not a measurement"},
        "economics": economic_assumptions or {"hourly_labor_rate": "60", "currency": "USD", "inference_cost_basis": "unknown", "compute_cost_per_second": None},
        "serialization": {"commitment_algorithm": "SHA-256 development fixture"},
    }


def start_development_rehearsal(
    coordinator: EvaluationCoordinator, *, protocol_version: str, actor: str,
    model_identity: ModelIdentity | None = None,
    replacement_identities: tuple[ModelIdentity, ...] = (),
    requested_settings: dict[str, Any] | None = None,
    economic_assumptions: dict[str, Any] | None = None,
) -> EvaluationLifecycle:
    """Advance only an explicitly development-fixture run through start."""
    record = coordinator.create_preparation(protocol_version, development_fixture=True)
    for decision in RESEARCH_DECISIONS:
        record, _ = coordinator.transition(
            record.run_id, "approve_decision", decision=decision, actor="development fixture automation",
            approved=True, rationale="Development-only automation; this is not methodology approval.",
            evidence_locator="development-fixture rehearsal code",
        )
    configuration = _development_configuration(model_identity, replacement_identities, requested_settings, economic_assumptions)
    if model_identity is not None:
        configuration["retry_policy"] = {"max_attempts": 1 + len(replacement_identities), "max_retries": len(replacement_identities), "recovery_reasons": ["invalid_output", "timeout"]}
    record, config_hash = coordinator.transition(
        record.run_id, "freeze", configuration=configuration, actor="development fixture automation",
        explicit_confirmation=f"FREEZE {record.run_id}",
    )
    population = generate_development_fixture_population(
        development_fixture_recipes(), development_seed=b"SWE-H3A-R2-development-only-seed-0001",
        frozen_configuration_sha256=config_hash,
    )
    record, _ = coordinator.transition(record.run_id, "seal_population", population=population, actor="development fixture automation")
    record, _ = coordinator.transition(
        record.run_id, "register_commitment", published_sha256=population.commitment.reference_sha256,
        publication_locator="local development fixture only; not publicly published", actor="development fixture automation",
    )
    record, _ = coordinator.transition(
        record.run_id, "start_execution", actor="development fixture automation",
        explicit_confirmation=f"START EVALUATION {record.run_id} {config_hash[:12]}",
        current_configuration_sha256=config_hash,
    )
    if record.run_kind != "development_fixture" or record.stage != LifecycleStage.EXECUTING.value:
        raise LifecycleError("development rehearsal did not reach its expected isolated stage")
    return record
