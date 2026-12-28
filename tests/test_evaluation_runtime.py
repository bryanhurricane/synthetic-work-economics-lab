"""Full controlled-lifecycle rehearsal over development-only fixtures."""

from __future__ import annotations

import hashlib
import sys
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from types import SimpleNamespace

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
from synthetic_work_economics.experiments.invoice_processing.development_rehearsal import start_development_rehearsal
from synthetic_work_economics.experiments.invoice_processing.evaluation_runtime import frozen_executor_costing
from synthetic_work_economics.experiments.invoice_processing.measurement import inference_cost_from_record
import app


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


def _open_development_run(tmp_path, *, stop_after=LifecycleStage.EXECUTING.value):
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
    if stop_after == LifecycleStage.SEALED.value:
        return store, coordinator, record, config_hash, population
    record, _ = coordinator.transition(
        record.run_id, "register_commitment", published_sha256=population.commitment.reference_sha256,
        publication_locator="development fixture only; no publication", actor="development test researcher",
    )
    if stop_after == LifecycleStage.COMMITTED.value:
        return store, coordinator, record, config_hash, population
    record, _ = coordinator.transition(
        record.run_id, "start_execution", actor="development test researcher",
        explicit_confirmation=f"START EVALUATION {record.run_id} {config_hash[:12]}",
        current_configuration_sha256=config_hash,
    )
    if stop_after != LifecycleStage.EXECUTING.value:
        raise AssertionError(f"unsupported development fixture stop stage: {stop_after}")
    return store, coordinator, record, config_hash, population


def test_evaluation_workspace_renders_every_commitment_and_post_lock_stage(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SWE_EVALUATION_DIR", str(tmp_path / "isolated-evaluation"))
    monkeypatch.setenv("SWE_WORKBENCH_DIR", str(tmp_path / "isolated-workbench"))
    monkeypatch.delenv("SWE_PUBLIC_MODE", raising=False)
    monkeypatch.delenv("SWE_DEMONSTRATION_ONLY", raising=False)
    store, coordinator, record, config_hash, population = _open_development_run(
        tmp_path, stop_after=LifecycleStage.SEALED.value,
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"

    def render_evaluation():
        rendered = AppTest.from_file(str(app_path), default_timeout=30).run()
        rendered.radio(key="workspace-mode").set_value("Evaluation (locked)").run()
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        return rendered

    def download_labels(rendered):
        return {item.label for item in rendered.get("download_button")}

    def download_keys(rendered):
        return {item.key for item in rendered.get("download_button")}

    def action_keys(rendered):
        return {item.key for item in rendered.button}

    rendered = render_evaluation()
    assert "Download pre-execution commitment metadata" in download_labels(rendered)
    assert f"evaluation-commitment-export-{record.run_id}" in download_keys(rendered)

    record, _ = coordinator.transition(
        record.run_id, "register_commitment", published_sha256=population.commitment.reference_sha256,
        publication_locator="development fixture only; no publication", actor="development test researcher",
    )
    rendered = render_evaluation()
    assert "Download pre-execution commitment metadata" in download_labels(rendered)
    assert f"evaluation-start-execution-{record.run_id}" in action_keys(rendered)

    record, _ = coordinator.transition(
        record.run_id, "start_execution", actor="development test researcher",
        explicit_confirmation=f"START EVALUATION {record.run_id} {config_hash[:12]}",
        current_configuration_sha256=config_hash,
    )
    rendered = render_evaluation()
    assert "Download pre-execution commitment metadata" in download_labels(rendered)
    assert any(item.label == "Begin next assigned invoice" for item in rendered.button)

    runner = ControlledWorkflowRunner(coordinator)
    for assignment in sorted(record.assignments, key=lambda item: (item["block_id"], item["presentation_position"])):
        view = runner.assigned_case(record.run_id)
        assert (view.case_id, view.workflow_id, view.block_id, view.presentation_position) == (
            assignment["case_id"], assignment["workflow_id"], assignment["block_id"], assignment["presentation_position"],
        )
        reference = population.references[view.case_id]
        expected = _fixture_output(view.invoice, reference, view.workflow_id)
        if view.workflow_id == "manual":
            runner.submit_manual(
                record.run_id, expected, actor="synthetic manual reviewer",
                current_configuration_sha256=config_hash, active_human_effort_ms=Decimal("1"),
                review_elapsed_ms=Decimal("1"),
            )
        else:
            candidate = runner.run_agent_attempt(
                record.run_id, _MockExecutor("mock-primary", "mock-digest-primary", expected),
                actor="synthetic mock reviewer", current_configuration_sha256=config_hash,
            )
            assert candidate.provisional_output is not None
            runner.submit_agent_review(
                record.run_id, expected, actor="synthetic human reviewer",
                current_configuration_sha256=config_hash, active_human_effort_ms=Decimal("1"),
                review_elapsed_ms=Decimal("1"),
            )

    record = store.load(record.run_id)
    assert len(record.assignments) == 24
    assert len(record.terminal_cases) == 24
    assert sum(item["workflow_id"] == "manual" for item in record.assignments) == 12
    assert sum(item["workflow_id"] == "agent-assisted" for item in record.assignments) == 12
    assert sum(len(item["evidence"].get("execution_attempts", ())) for item in record.terminal_cases.values()) == 12

    record, _ = coordinator.transition(
        record.run_id, "lock_execution", actor="development test researcher",
        explicit_confirmation=f"LOCK RESULTS {record.run_id}",
    )
    rendered = render_evaluation()
    assert f"evaluation-release-{record.run_id}" in action_keys(rendered)
    assert "Download pre-execution commitment metadata" not in download_labels(rendered)

    record, _ = coordinator.transition(
        record.run_id, "authorize_reference_release", actor="development test researcher",
        explicit_confirmation=f"RELEASE REFERENCES {record.run_id}", evidence_locator="development fixture only",
    )
    rendered = render_evaluation()
    assert f"evaluation-verify-{record.run_id}" in action_keys(rendered)
    assert "Download pre-execution commitment metadata" not in download_labels(rendered)

    record, verification = coordinator.transition(
        record.run_id, "verify_released_references", actor="development test researcher",
    )
    assert verification["status"] == "verified"
    rendered = render_evaluation()
    assert f"evaluation-score-{record.run_id}" in action_keys(rendered)
    assert "Download pre-execution commitment metadata" not in download_labels(rendered)

    record, _ = coordinator.transition(record.run_id, "score_locked_cases", actor="development test researcher")
    rendered = render_evaluation()
    assert "Download scored reproducibility package" in download_labels(rendered)
    assert "Download pre-execution commitment metadata" not in download_labels(rendered)
    assert not list(rendered.exception)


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
    partial_effort_case = next(item["case_id"] for item in record.assignments if item["workflow_id"] == "manual")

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
                active_effort_completeness="partial" if view.case_id == partial_effort_case else "complete",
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
                active_effort_completeness="complete",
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
    recovery_attempts = record.terminal_cases[recovery_case["case_id"]]["evidence"]["execution_attempts"]
    assert [item["inference_cost"] for item in recovery_attempts] == ["0.005", "0.01"]
    technical_attempts = record.terminal_cases[technical_case["case_id"]]["evidence"]["execution_attempts"]
    assert [item["inference_cost"] for item in technical_attempts] == ["0.004", "0.006"]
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
    assert economics["agent-assisted"]["cost_complete"] is True
    assert economics["agent-assisted"]["total_workflow_cost"] is not None
    assert economics["agent-assisted"]["correctly_dispositioned_count"] > 0
    assert economics["agent-assisted"]["cost_per_correctly_dispositioned"] is not None
    assert economics["manual"]["total_workflow_cost"] is None
    assert Decimal(economics["manual"]["known_cost_subtotal"]) > 0
    assert economics["manual"]["cost_complete"] is False
    assert economics["agent-assisted"]["total_workflow_cost"] == "0.4000000000000000000000000000"
    assert Decimal(economics["agent-assisted"]["known_cost_subtotal"]) > 0
    assert economics["agent-assisted"]["cost_complete"] is True
    partial_record = record.terminal_cases[partial_effort_case]
    assert partial_record["evidence"]["review_interval"]["effort_completeness"] == "partial"
    measures = export["economic_reconstruction"]["derived_case_measurements"]["manual"]
    measured_case = measures[partial_effort_case] if isinstance(measures, dict) else next(item for item in measures if item["case_id"] == partial_effort_case)
    assert measured_case["measurement"]["active_effort_completeness"] == "partial"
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


def test_app_test_production_route_runs_timeout_recovery_and_final_disposition(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("SWE_EVALUATION_DIR", str(tmp_path / "route-store"))
    monkeypatch.setenv("SWE_EVALUATION_MOCK_PROVIDER", "1")
    monkeypatch.delenv("SWE_PUBLIC_MODE", raising=False)
    monkeypatch.delenv("SWE_DEMONSTRATION_ONLY", raising=False)
    store = EvaluationStore(tmp_path / "route-store")
    coordinator = EvaluationCoordinator(store)
    record = start_development_rehearsal(coordinator, protocol_version="app-route-fixture-only", actor="fixture automation")
    population = generate_development_fixture_population(
        _development_recipes(), development_seed=b"SWE-H3A-R2-development-only-seed-0001",
        frozen_configuration_sha256=record.frozen_configuration_sha256,
    )
    runner = ControlledWorkflowRunner(coordinator)
    for assignment in sorted((item for item in record.assignments if item["block_id"] == "block-1"), key=lambda item: item["presentation_position"]):
        view = runner.assigned_case(record.run_id)
        output = _fixture_output(view.invoice, population.references[view.case_id], "manual")
        runner.submit_manual(record.run_id, output, actor="fixture reviewer", current_configuration_sha256=record.frozen_configuration_sha256, active_human_effort_ms=Decimal("1"), review_elapsed_ms=Decimal("1"))

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    rendered = AppTest.from_file(str(app_path), default_timeout=30).run()
    rendered.radio(key="workspace-mode").set_value("Evaluation (locked)").run()
    case_id = store.load(record.run_id)._next_assignment()["case_id"]
    actor_key = "evaluation-reviewer-identity"
    begin_case_key = f"evaluation-begin-case-{record.run_id}-{case_id}"
    rendered.text_input(key=actor_key).set_value("AppTest reviewer").run()
    rendered.button(key=begin_case_key).click().run()
    assert not list(rendered.exception)

    model_key = f"evaluation-mock-model-{record.run_id}-{case_id}"
    run_key = f"evaluation-run-agent-{record.run_id}-{case_id}"
    primary = store.load(record.run_id).frozen_configuration["model"]
    primary_label = f"{primary['identifier']} · {primary['digest']}"
    rendered.text_input(key=actor_key).set_value("").run()
    rendered.selectbox(key=model_key).set_value(primary_label).run()
    assert not list(rendered.exception)
    assert rendered.button(key=run_key).disabled is True
    rendered.text_input(key=actor_key).set_value("AppTest reviewer").run()
    assert rendered.button(key=run_key).disabled is False
    rendered.checkbox(key=f"evaluation-mock-timeout-{record.run_id}-{case_id}").check().run()
    rendered.button(key=run_key).click().run()
    assert not list(rendered.exception)
    current = store.load(record.run_id)
    assert current.active_case.get("execution_attempts"), (current.active_case, [item.value for item in rendered.error], [item.value for item in rendered.info])
    assert current.active_case["execution_attempts"][0]["status"] == "timeout", current.active_case["execution_attempts"][0].get("failure_reason")
    rendered.button(key=f"evaluation-resume-case-{record.run_id}-{case_id}").click().run()
    assert not list(rendered.exception)
    rendered.button(key=f"controlled-review-timer:{record.run_id}:{case_id}-begin").click().run()

    reason_key = f"evaluation-recovery-reason-{record.run_id}-{case_id}"
    replacement = primary["approved_replacements"][0]
    replacement_label = f"{replacement['identifier']} · {replacement['digest']}"
    rendered.selectbox(key=model_key).set_value(replacement_label).run()
    rendered.selectbox(key=reason_key).set_value("Choose a recovery reason").run()
    assert rendered.button(key=run_key).disabled is True
    rendered.selectbox(key=reason_key).set_value("timeout").run()
    assert rendered.button(key=run_key).disabled is False
    rendered.button(key=run_key).click().run()
    assert not list(rendered.exception)
    assert len(store.load(record.run_id).active_case["execution_attempts"]) == 2

    case = ControlledWorkflowRunner(coordinator).assigned_case(record.run_id)
    assert case.provisional_output is not None
    candidate_record = store.load(record.run_id)
    candidate_evidence = deepcopy(candidate_record.active_case["agent_candidate"])
    attempts_before_review = deepcopy(candidate_record.active_case["execution_attempts"])
    assert any("Agent recommendation (provisional)" in item.value for item in rendered.markdown)
    assert any("Behavioral integrity evidence" in item.value for item in rendered.markdown)
    assert any("No candidate material deviation detected" in item.value for item in rendered.success)
    table_columns = [set(table.value.columns) for table in rendered.dataframe]
    assert any({"Field", "Status", "Source value", "Workflow value", "Explanation"} <= columns for columns in table_columns)
    assert any({"Verification check", "Status", "Explanation"} <= columns for columns in table_columns)
    expander_labels = {item.label for item in rendered.get("expander")}
    assert "Initial model output checks" in expander_labels
    assert "Technical evidence · original execution events" in expander_labels
    prefix = f"evaluation-{record.run_id}-{case_id}-agent-review"
    rendered.button(key=f"controlled-review-timer:{record.run_id}:{case_id}-resume").click().run()
    rendered.button(key=f"{prefix}-preview").click().run()
    decision = case.provisional_output.decision.value
    rendered.radio(key=f"{prefix}-disposition").set_value(decision).run()
    if decision == Decision.ESCALATE.value:
        rendered.selectbox(key=f"{prefix}-reason").set_value(case.provisional_output.primary_escalation_reason.value).run()
    rendered.button(key=f"{prefix}-submit").click().run()
    assert not list(rendered.exception)
    persisted_after_review = store.load(record.run_id)
    assert case_id in persisted_after_review.terminal_cases
    final_evidence = persisted_after_review.terminal_cases[case_id]["evidence"]
    assert final_evidence["initial_validation"] == candidate_evidence["initial_validation"]
    assert final_evidence["initial_grounding"] == candidate_evidence["initial_grounding"]
    assert final_evidence["execution_attempts"] == attempts_before_review

    # A second production-route case exercises explicit technical-failure closure.
    next_case_id = store.load(record.run_id)._next_assignment()["case_id"]
    rendered.button(key=f"evaluation-begin-case-{record.run_id}-{next_case_id}").click().run()
    next_model_key = f"evaluation-mock-model-{record.run_id}-{next_case_id}"
    next_run_key = f"evaluation-run-agent-{record.run_id}-{next_case_id}"
    rendered.selectbox(key=next_model_key).set_value(primary_label).run()
    rendered.checkbox(key=f"evaluation-mock-timeout-{record.run_id}-{next_case_id}").check().run()
    rendered.button(key=next_run_key).click().run()
    assert not list(rendered.exception)
    rendered.button(key=f"evaluation-resume-case-{record.run_id}-{next_case_id}").click().run()
    timer_begin_key = f"controlled-review-timer:{record.run_id}:{next_case_id}-begin"
    rendered.button(key=timer_begin_key).click().run()
    reason_text_key = f"evaluation-tech-reason-{record.run_id}-{next_case_id}"
    rendered.text_input(key=reason_text_key).set_value("Provider timeout; recovery not required in this development route check.").run()
    closure_key = f"evaluation-close-tech-{record.run_id}-{next_case_id}"
    rendered.button(key=closure_key).click().run()
    assert not list(rendered.exception)
    assert store.load(record.run_id).terminal_cases[next_case_id]["terminal_status"] == "technical_failure"


def test_live_development_executor_binds_exact_model_and_optional_zero_seed(tmp_path):
    from synthetic_work_economics.ollama import OllamaClient, OllamaProvider
    from synthetic_work_economics.experiments.invoice_processing import OllamaAgentExecutor

    primary = ModelIdentity("ollama", "local-model:latest", digest="sha256:primary", parameter_size="4B", quantization="Q4_K_M")
    replacement = ModelIdentity("ollama", "local-replacement:latest", digest="sha256:replacement", parameter_size="8B", quantization="Q4_K_M")
    store = EvaluationStore(tmp_path / "live-config")
    coordinator = EvaluationCoordinator(store)
    record = start_development_rehearsal(
        coordinator, protocol_version="development-only-live-config", actor="fixture automation",
        model_identity=primary, replacement_identities=(replacement,),
        requested_settings={"temperature": 0, "num_predict": 1600, "timeout_seconds": 180, "context_window": 4096, "seed": 0},
    )
    configuration = record.frozen_configuration
    assert configuration["model"]["identifier"] == primary.model_name
    assert configuration["model"]["digest"] == primary.digest
    assert configuration["model"]["approved_replacements"] == [{"identifier": replacement.model_name, "digest": replacement.digest}]
    assert configuration["requested_inference_settings"]["seed"] == 0
    assert configuration["runtime_confirmed_settings"]["status"] == "unavailable"
    executor = OllamaAgentExecutor(
        OllamaProvider(OllamaClient(transport=lambda *_: (503, "unavailable"))), primary.model_name,
        model_identity=primary, timeout_seconds=180, context_window=4096, seed=0,
    )
    ControlledWorkflowRunner._assert_executor_matches_frozen(record, executor)


@pytest.mark.parametrize("basis, economics, expected_cost", [
    ("local_compute_allocation", {"currency": "USD", "inference_cost_basis": "local_compute_allocation", "local_compute_assumptions": {"currency": "USD", "cost_per_second": "0.04", "notes": "fixture"}}, Decimal("0.00048")),
    ("local_compute_allocation", {"currency": "USD", "inference_cost_basis": "local_compute_allocation", "local_compute_assumptions": {"currency": "USD", "cost_per_second": "0", "notes": "confirmed zero"}}, Decimal("0")),
    ("illustrative_token_pricing", {"currency": "USD", "inference_cost_basis": "illustrative_token_pricing", "model_cost_profiles": [{"provider": "ollama", "identifier": "frozen-model:latest", "digest": "sha256:frozen", "currency": "USD", "input_rate_per_million_tokens": "1", "output_rate_per_million_tokens": "2", "rate_source": "user-defined", "is_illustrative": True, "notes": "development fixture"}]}, Decimal("0.0002")),
    ("unknown", {"currency": "USD", "inference_cost_basis": "unknown"}, None),
])
def test_controlled_production_executor_uses_frozen_cost_basis_and_rates(tmp_path, basis, economics, expected_cost):
    from synthetic_work_economics.providers.base import ExecutionRecord

    identity = ModelIdentity("ollama", "frozen-model:latest", digest="sha256:frozen", parameter_size="4B", quantization="Q4_K_M")
    store = EvaluationStore(tmp_path / f"frozen-{basis}")
    coordinator = EvaluationCoordinator(store)
    record = start_development_rehearsal(
        coordinator, protocol_version="development-only-costing", actor="fixture automation",
        model_identity=identity, economic_assumptions={"hourly_labor_rate": "60", **economics},
    )
    installed = SimpleNamespace(name=identity.model_name, digest=identity.digest, parameter_size=identity.parameter_size, quantization=identity.quantization)
    executor = app._controlled_ollama_executor(record, installed, "http://127.0.0.1:11434")
    assert executor.inference_cost_basis == basis
    ControlledWorkflowRunner._assert_executor_matches_frozen(record, executor)
    if basis != "unknown":
        defaulted = replace(executor, inference_cost_basis="unknown", cost_assumptions=None, cost_profile=None)
        with pytest.raises(LifecycleError, match="inference-cost basis"):
            ControlledWorkflowRunner._assert_executor_matches_frozen(record, defaulted)
    execution = ExecutionRecord(
        provider_id="ollama", provider_model_id=identity.model_name, model_display_name=identity.model_name,
        model_version_or_digest=identity.digest, input_tokens=120, output_tokens=40,
        input_token_source="provider_native", output_token_source="provider_native",
        prompt_eval_duration_ms=Decimal("4"), generation_duration_ms=Decimal("8"), total_duration_ms=Decimal("12"),
        load_duration_ms=Decimal("0"), status="completed", timestamp_utc="2026-12-27T00:00:00Z",
        workload_id="fixture-case", run_id="fixture-run", response_text="{}",
    )
    assert inference_cost_from_record(execution, executor.cost_assumptions, executor.cost_profile, "USD", executor.inference_cost_basis) == expected_cost
    missing = replace(execution, input_tokens=None, output_tokens=None, total_duration_ms=None)
    assert inference_cost_from_record(missing, executor.cost_assumptions, executor.cost_profile, "USD", executor.inference_cost_basis) is None
    if basis == "local_compute_allocation":
        altered = replace(executor, cost_assumptions=type(executor.cost_assumptions)("USD", Decimal("0.05"), "tampered"))
        with pytest.raises(LifecycleError, match="local-compute assumptions"):
            ControlledWorkflowRunner._assert_executor_matches_frozen(record, altered)
    elif basis == "illustrative_token_pricing":
        altered = replace(executor, cost_profile=replace(executor.cost_profile, output_rate_per_million_tokens=Decimal("9")))
        with pytest.raises(LifecycleError, match="pricing profile"):
            ControlledWorkflowRunner._assert_executor_matches_frozen(record, altered)


def test_frozen_token_profile_is_selected_by_replacement_identity(tmp_path):
    primary = ModelIdentity("ollama", "primary:latest", digest="sha256:primary", parameter_size="4B", quantization="Q4_K_M")
    replacement = ModelIdentity("ollama", "replacement:latest", digest="sha256:replacement", parameter_size="8B", quantization="Q4_K_M")
    economics = {
        "currency": "USD", "inference_cost_basis": "illustrative_token_pricing",
        "model_cost_profiles": [
            {"provider": "ollama", "identifier": primary.model_name, "digest": primary.digest, "currency": "USD", "input_rate_per_million_tokens": "1", "output_rate_per_million_tokens": "2"},
            {"provider": "ollama", "identifier": replacement.model_name, "digest": replacement.digest, "currency": "USD", "input_rate_per_million_tokens": "3", "output_rate_per_million_tokens": "4"},
        ],
    }
    store = EvaluationStore(tmp_path / "replacement-profile")
    record = start_development_rehearsal(
        EvaluationCoordinator(store), protocol_version="development-only-costing", actor="fixture automation",
        model_identity=primary, replacement_identities=(replacement,), economic_assumptions=economics,
    )
    basis, assumptions, profile = frozen_executor_costing(record, replacement)
    assert basis == "illustrative_token_pricing"
    assert assumptions is None
    assert profile.model_identity == replacement
    assert profile.input_rate_per_million_tokens == Decimal("3")
    with pytest.raises(LifecycleError, match="one exact profile"):
        frozen_executor_costing(record, ModelIdentity("ollama", replacement.model_name, digest="sha256:other"))


def test_configuration_collector_records_unknown_runtime_and_observed_dirty_tree(monkeypatch):
    dependency_fixture = {
        "verified": True,
        "lock_sha256": "fixture-lock-sha256",
        "locked_packages": {"fixture-package": "1.0"},
        "mismatches": {},
        "platform": "fixture-platform",
        "machine": "fixture-machine",
    }
    monkeypatch.setattr(
        "synthetic_work_economics.experiments.invoice_processing.evaluation_configuration.verify_dependency_lock",
        lambda _path: dict(dependency_fixture),
    )
    monkeypatch.setattr(
        "synthetic_work_economics.experiments.invoice_processing.evaluation_configuration.application_revision_metadata",
        lambda _root: {"commit": "a" * 40, "working_tree_status": "dirty", "source": "test fixture"},
    )
    identity = ModelIdentity("mock", "fixture-model", digest="fixture-digest", parameter_size="fixture", quantization="fixture")
    arguments = dict(
        repository_root=".", model_identity=identity, runtime_name="mock-runtime", runtime_version=None,
        requested_inference_settings={"temperature": 0, "num_predict": 1600, "timeout_seconds": 30, "context_window": None, "seed": 0},
        runtime_confirmed_settings={"status": "unavailable", "settings": None, "reason": "mock runtime provides no confirmation"},
        retry_policy={"max_attempts": 1, "max_retries": 0},
        matching_approval={"status": "pending_researcher_approval", "evidence_locator": "none"},
        behavioral_materiality_approval={"status": "pending_researcher_approval"},
        financial_exposure_approval={"status": "pending_researcher_approval"},
        human_effort_boundaries={"status": "pending_researcher_approval"},
        economic_assumptions={"status": "pending_researcher_approval"},
    )
    snapshot = collect_frozen_configuration(**arguments)
    assert snapshot["requested_inference_settings"]["seed"] == 0
    assert snapshot["runtime_confirmed_settings"]["status"] == "unavailable"
    assert snapshot["runtime"]["version_status"] == "unavailable"
    assert snapshot["repository"]["working_tree_clean"] is False
    assert snapshot["matching"]["status"] == "pending_researcher_approval"
    monkeypatch.setattr(
        "synthetic_work_economics.experiments.invoice_processing.evaluation_configuration.verify_dependency_lock",
        lambda _path: {**dependency_fixture, "verified": False, "mismatches": {"fixture-package": {"locked": "1.0", "installed": "0.9"}}},
    )
    with pytest.raises(ValueError, match="active environment does not match requirements-lock.txt"):
        collect_frozen_configuration(**arguments)


def test_dependency_lock_exact_versions_verify_and_detect_drift(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import synthetic_work_economics.experiments.invoice_processing.dependency_lock as dependency_lock

    lock = tmp_path / "requirements-lock.txt"
    lock.write_text("pytest==9.2.0\n", encoding="utf-8")
    monkeypatch.setattr(
        dependency_lock.importlib.metadata, "distributions",
        lambda: [SimpleNamespace(metadata={"Name": "pytest"}, version="9.2.0")],
    )
    observed = verify_dependency_lock(lock)
    assert observed["verified"] is True
    lock.write_text("pytest==0.0.1\n", encoding="utf-8")
    drift = verify_dependency_lock(lock)
    assert drift["verified"] is False
    assert drift["mismatches"]["pytest"]["locked"] == "0.0.1"
