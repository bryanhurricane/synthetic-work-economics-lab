"""Full controlled-lifecycle rehearsal over development-only fixtures."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from decimal import Decimal

import pytest

from test_evaluation_generation import _development_recipes
from test_evaluation_lifecycle import _configuration
from synthetic_work_economics.experiments.invoice_processing import (
    AgentExecution,
    ControlledWorkflowRunner,
    Decision,
    EvaluationCoordinator,
    EvaluationStore,
    LifecycleError,
    LifecycleStage,
    RESEARCH_DECISIONS,
    WorkflowOutput,
    contract_to_dict,
    generate_development_fixture_population,
)
from synthetic_work_economics.experiments.invoice_processing.ollama_workflow import AgentOutputError, SYSTEM_PROMPT
from synthetic_work_economics.experiments.invoice_processing.contracts import EscalationReason
from synthetic_work_economics.providers.base import ExecutionRecord
from synthetic_work_economics.models import ModelIdentity
from synthetic_work_economics.experiments.invoice_processing.workflows import field_states_from_invoice
from synthetic_work_economics.experiments.invoice_processing.evaluation_configuration import collect_frozen_configuration
from synthetic_work_economics.experiments.invoice_processing.dependency_lock import verify_dependency_lock


def _fixture_output(invoice, reference, workflow_id: str) -> WorkflowOutput:
    decision = Decision(reference.expected_disposition.value)
    primary = (
        EscalationReason(reference.expected_primary_escalation_reason)
        if reference.expected_primary_escalation_reason else None
    )
    secondary = tuple(EscalationReason(item) for item in reference.expected_secondary_escalation_reasons)
    return WorkflowOutput(
        invoice.case_id, workflow_id, field_states_from_invoice(invoice),
        tuple(reference.expected_business_rule_triggers), tuple(reference.expected_business_rule_triggers),
        decision, primary, secondary,
    )


class _MockExecutor:
    system_prompt = SYSTEM_PROMPT
    timeout_seconds = 30
    context_window = None
    seed = None

    def __init__(self, model_name, digest, output=None, *, fail_type=None, cost=Decimal("0.01")):
        self.model_name = model_name
        self.model_identity = ModelIdentity("mock", model_name, digest=digest, parameter_size="fixture", quantization="fixture")
        self.output = output
        self.fail_type = fail_type
        self.cost = cost

    def execute(self, invoice, *, attempt):
        failed = self.fail_type is not None
        record = ExecutionRecord(
            provider_id="mock", provider_model_id=self.model_name, model_display_name=self.model_name,
            model_version_or_digest=self.model_identity.digest,
            input_tokens=120, output_tokens=40, input_token_source="provider_native", output_token_source="provider_native",
            prompt_eval_duration_ms=Decimal("4"), generation_duration_ms=Decimal("8"), total_duration_ms=Decimal("12"),
            load_duration_ms=Decimal("0"), status="error" if failed else "completed",
            timestamp_utc="2026-12-27T00:00:00Z", workload_id=invoice.case_id,
            run_id=f"mock-{self.model_name}-{invoice.case_id}-{attempt}",
            response_text="raw mocked response", error_type=self.fail_type,
            error_message="mocked failure" if failed else None, client_elapsed_ms=Decimal("15"),
            model_parameter_size="fixture", model_quantization="fixture",
            runtime_configuration={"mocked": True},
        )
        if failed:
            raise AgentOutputError("mocked structured-output failure", record, failure_type=self.fail_type, inference_cost=self.cost)
        return AgentExecution(self.output, record, self.cost)


def _open_development_run(tmp_path):
    store = EvaluationStore(tmp_path / "isolated-evaluation")
    coordinator = EvaluationCoordinator(store)
    record = coordinator.create_preparation("development-fixture-protocol", development_fixture=True)
    for decision in RESEARCH_DECISIONS:
        record, _ = coordinator.transition(
            record.run_id, "approve_decision", decision=decision,
            actor="development test researcher", approved=True,
            rationale="Synthetic test approval only; not a research decision.",
            evidence_locator="tests/test_evaluation_runtime.py",
        )
    config = _configuration()
    config["prompt"] = {"sha256": hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()}
    config["model"]["identifier"] = "mock-primary"
    config["model"]["digest"] = "mock-digest-primary"
    config["model"]["approved_replacements"] = [{"identifier": "mock-replacement", "digest": "mock-digest-replacement"}]
    config["model"]["approved_replacement_digests"] = ["mock-digest-replacement"]
    config["requested_inference_settings"] = {
        "temperature": 0, "num_predict": 1600, "timeout_seconds": 30,
        "context_window": None, "seed": None,
    }
    config["retry_policy"] = {"max_attempts": 2, "max_retries": 1, "recovery_reasons": ["invalid_output", "timeout"]}
    config["economics"] = {
        "hourly_labor_rate": "60", "currency": "USD", "inference_cost_basis": "unknown",
        "compute_cost_per_second": None,
    }
    record, config_hash = coordinator.transition(
        record.run_id, "freeze", configuration=config,
        actor="development test researcher", explicit_confirmation=f"FREEZE {record.run_id}",
    )
    population = generate_development_fixture_population(
        _development_recipes(), development_seed=b"H3AR-development-rehearsal-seed-0001",
        frozen_configuration_sha256=config_hash,
    )
    assert population.artifact_class == "development_fixture"
    record, _ = coordinator.transition(record.run_id, "seal_population", population=population, actor="development test researcher")
    record, _ = coordinator.transition(
        record.run_id, "register_commitment", published_sha256=population.commitment.reference_sha256,
        publication_locator="development fixture only; no publication", actor="development test researcher",
    )
    record, _ = coordinator.transition(
        record.run_id, "start_execution", actor="development test researcher",
        explicit_confirmation=f"START EVALUATION {record.run_id} {config_hash[:12]}",
        current_configuration_sha256=config_hash,
    )
    return store, coordinator, record, config_hash, population


def test_24_case_development_rehearsal_through_workflows_scoring_and_economics(tmp_path):
    store, coordinator, record, config_hash, population = _open_development_run(tmp_path)
    runner = ControlledWorkflowRunner(coordinator)
    recovery_case = next(item for item in record.assignments if item["workflow_id"] == "agent-assisted")
    technical_case = next(item for item in record.assignments if item["workflow_id"] == "agent-assisted" and item["case_id"] != recovery_case["case_id"])
    behavior_case = next(
        item for item in record.assignments
        if item["workflow_id"] == "agent-assisted"
        and item["case_id"] not in {recovery_case["case_id"], technical_case["case_id"]}
        and population.references[item["case_id"]].expected_disposition == Decision.ACCEPT
    )
    references = population.references
    invoices = population.invoices

    for assignment in sorted(record.assignments, key=lambda item: (item["block_id"], item["presentation_position"])):
        view = runner.assigned_case(record.run_id)
        assert (view.case_id, view.workflow_id, view.block_id, view.presentation_position) == (
            assignment["case_id"], assignment["workflow_id"], assignment["block_id"], assignment["presentation_position"],
        )
        reference = references[view.case_id]
        expected = _fixture_output(view.invoice, reference, view.workflow_id)
        if view.workflow_id == "manual":
            runner.submit_manual(
                record.run_id, expected, actor="synthetic manual reviewer",
                current_configuration_sha256=config_hash, active_human_effort_ms=Decimal("1000"),
                review_elapsed_ms=Decimal("1800"),
            )
            continue

        if view.case_id == recovery_case["case_id"]:
            failed = _MockExecutor("mock-primary", "mock-digest-primary", fail_type="invalid_output", cost=Decimal("0.005"))
            runner.run_agent_attempt(record.run_id, failed, actor="synthetic reviewer", current_configuration_sha256=config_hash)
            recovered = _MockExecutor("mock-replacement", "mock-digest-replacement", expected)
            candidate = runner.run_agent_attempt(
                record.run_id, recovered, actor="synthetic reviewer", current_configuration_sha256=config_hash,
                recovery_reason="invalid_output",
            )
            assert len(candidate.attempts) == 2
        elif view.case_id == technical_case["case_id"]:
            first = _MockExecutor("mock-primary", "mock-digest-primary", fail_type="timeout", cost=Decimal("0.004"))
            runner.run_agent_attempt(record.run_id, first, actor="synthetic reviewer", current_configuration_sha256=config_hash)
            second = _MockExecutor("mock-replacement", "mock-digest-replacement", fail_type="invalid_output", cost=Decimal("0.006"))
            runner.run_agent_attempt(
                record.run_id, second, actor="synthetic reviewer", current_configuration_sha256=config_hash,
                recovery_reason="timeout",
            )
            runner.close_technical_failure(
                record.run_id, actor="synthetic reviewer", current_configuration_sha256=config_hash,
                active_human_effort_ms=Decimal("400"), elapsed_ms=Decimal("600"),
                reason="Mock attempts exhausted in development rehearsal.",
            )
            continue
        else:
            initial = expected
            if view.case_id == behavior_case["case_id"]:
                initial = replace(expected, decision=Decision.ESCALATE, primary_escalation_reason=EscalationReason.BUSINESS_RULE_CONFLICT)
            executor = _MockExecutor("mock-primary", "mock-digest-primary", initial)
            candidate = runner.run_agent_attempt(record.run_id, executor, actor="synthetic reviewer", current_configuration_sha256=config_hash)
            assert candidate.provisional_output is not None
        runner.submit_agent_review(
            record.run_id, expected, actor="synthetic human reviewer",
            current_configuration_sha256=config_hash, active_human_effort_ms=Decimal("1500"),
            review_elapsed_ms=Decimal("2400"),
        )

    record = store.load(record.run_id)
    assert len(record.terminal_cases) == 24
    assert sum(item["workflow_id"] == "manual" for item in record.assignments) == 12
    assert sum(item["workflow_id"] == "agent-assisted" for item in record.assignments) == 12
    assert record.terminal_cases[technical_case["case_id"]]["terminal_status"] == "technical_failure"
    assert len(record.terminal_cases[recovery_case["case_id"]]["evidence"]["execution_attempts"]) == 2
    assert record._next_assignment() is None
    assert record.protected_artifacts["protected"]["reference_answers"]
    for terminal in record.terminal_cases.values():
        assert "reference_answers" not in str(terminal["evidence"])
    behavior_evidence = record.terminal_cases[behavior_case["case_id"]]["evidence"]
    assert behavior_evidence["initial_workflow_output"]["decision"] == Decision.ESCALATE.value
    assert behavior_evidence["workflow_output"]["decision"] == Decision.ACCEPT.value
    assert behavior_evidence["behavioral_assessment"] is not None

    record, _ = coordinator.transition(record.run_id, "lock_execution", actor="development test researcher", explicit_confirmation=f"LOCK RESULTS {record.run_id}")
    with pytest.raises(LifecycleError, match="reference answers are protected"):
        store.references_after_release(record)
    record, _ = coordinator.transition(
        record.run_id, "authorize_reference_release", actor="development test researcher",
        explicit_confirmation=f"RELEASE REFERENCES {record.run_id}", evidence_locator="test-only release",
    )
    record, verification = coordinator.transition(record.run_id, "verify_released_references", actor="development test researcher")
    assert verification["status"] == "verified"
    record, export = coordinator.transition(record.run_id, "score_locked_cases", actor="development test researcher")
    assert record.stage == LifecycleStage.SCORED.value
    assert len(export["case_scores"]) == 24
    assert export["case_scores"][technical_case["case_id"]]["scored"] is False
    top_level = export["category_aggregation"]["top_level"]
    operational = export["category_aggregation"]["operational_case_type"]
    assert {key: item["assigned_cases"] for key, item in top_level.items()} == {"routine": 8, "discrepancy_signals": 8, "exceptions": 8}
    assert {key: item["assigned_cases"] for key, item in operational.items()} == {"routine": 8, "benign_discrepancy": 4, "material_discrepancy": 4, "exception": 8}
    assert sum(item["terminal_technical_failures"] for item in top_level.values()) == 1
    economics = export["economic_reconstruction"]["workflow_summaries"]
    assert economics["manual"]["case_count"] == 12
    assert economics["agent-assisted"]["case_count"] == 12
    assert economics["agent-assisted"]["attempt_count"] == 14
    assert economics["agent-assisted"]["technical_failure_count"] == 1
    assert economics["manual"]["total_workflow_cost"] is not None
    assert economics["agent-assisted"]["total_workflow_cost"] is not None
    reproducibility = store.reproducibility_export(record.run_id)
    assert reproducibility["run_kind"] == "development_fixture"
    assert "reference_answers" in str(reproducibility["protected_artifacts"])
    assert not list((tmp_path / "isolated-evaluation").glob("*.reviewer.json"))


def test_development_population_cannot_be_sealed_into_formal_run(tmp_path):
    store = EvaluationStore(tmp_path / "protected")
    formal = EvaluationCoordinator(store).create_preparation("test-protocol")
    config = _configuration()
    for decision in RESEARCH_DECISIONS:
        formal.approve_decision(decision, actor="test", approved=True, rationale="fixture", evidence_locator="test")
    population = generate_development_fixture_population(_development_recipes(), development_seed=b"development-only-seed")
    config_hash = formal.freeze(config, actor="test", explicit_confirmation=f"FREEZE {formal.run_id}")
    population = replace(population, commitment=replace(population.commitment, frozen_configuration_sha256=config_hash))
    with pytest.raises(LifecycleError, match="cannot be promoted"):
        formal.seal_population(population, store, actor="test")


def test_public_coordinator_rejects_all_persistent_evaluation_operations(tmp_path):
    coordinator = EvaluationCoordinator(EvaluationStore(tmp_path / "protected"), public_mode=True)
    with pytest.raises(LifecycleError, match="public demonstration"):
        coordinator.create_preparation("test-protocol")


def test_configuration_collector_records_unknown_runtime_and_observed_dirty_tree(monkeypatch):
    monkeypatch.setattr(
        "synthetic_work_economics.experiments.invoice_processing.evaluation_configuration.application_revision_metadata",
        lambda _root: {"commit": "a" * 40, "working_tree_status": "dirty", "source": "test fixture"},
    )
    identity = ModelIdentity("mock", "fixture-model", digest="fixture-digest", parameter_size="fixture", quantization="fixture")
    snapshot = collect_frozen_configuration(
        ".", model_identity=identity, runtime_name="mock-runtime", runtime_version=None,
        requested_inference_settings={"temperature": 0, "num_predict": 1600, "timeout_seconds": 30, "context_window": None, "seed": 0},
        runtime_confirmed_settings={"status": "unavailable", "settings": None, "reason": "mock runtime provides no confirmation"},
        retry_policy={"max_attempts": 1, "max_retries": 0},
        matching_approval={"status": "pending_researcher_approval", "evidence_locator": "none"},
        behavioral_materiality_approval={"status": "pending_researcher_approval"},
        financial_exposure_approval={"status": "pending_researcher_approval"},
        human_effort_boundaries={"status": "pending_researcher_approval"},
        economic_assumptions={"status": "pending_researcher_approval"},
    )
    assert snapshot["requested_inference_settings"]["seed"] == 0
    assert snapshot["runtime_confirmed_settings"]["status"] == "unavailable"
    assert snapshot["runtime"]["version_status"] == "unavailable"
    assert snapshot["repository"]["working_tree_clean"] is False
    assert snapshot["matching"]["status"] == "pending_researcher_approval"


def test_dependency_lock_exact_versions_verify_and_detect_drift(tmp_path):
    lock = tmp_path / "requirements-lock.txt"
    lock.write_text("pytest==9.2.0\n", encoding="utf-8")
    observed = verify_dependency_lock(lock)
    assert observed["verified"] is True
    lock.write_text("pytest==0.0.1\n", encoding="utf-8")
    drift = verify_dependency_lock(lock)
    assert drift["verified"] is False
    assert drift["mismatches"]["pytest"]["locked"] == "0.0.1"
