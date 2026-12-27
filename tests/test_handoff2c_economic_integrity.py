"""Deterministic Handoff 2C accounting and provenance regressions."""

from types import SimpleNamespace
from dataclasses import replace
import json
import tempfile
import subprocess
from pathlib import Path
from decimal import Decimal
import pytest

from synthetic_work_economics.experiments.invoice_processing import Outcome, Decision, DecisionRecord, ExecutionAttemptRecord, summarize_attempts, evaluate_invoice, load_practice_invoices, load_practice_references, output_from_evaluation, illustrative_profile, calculate_financial_exposure, WorkbenchStore, new_session, AgentAssistedWorkflow, WorkflowRun, EventLog, FieldState, FieldClassification, Applicability, score_workflow_output, reconstruct_measurement, reconstruct_session_results, verify_session_evidence, contract_to_dict, contract_from_dict, workflow_cost
from synthetic_work_economics.experiments.invoice_processing.workbench import SessionConflictError
from synthetic_work_economics.models import ModelIdentity, ModelCostProfile
from synthetic_work_economics.experiments.invoice_processing.ollama_workflow import application_revision_metadata
from synthetic_work_economics.experiments.invoice_processing.measurement import inference_cost_from_record, LocalComputeCostAssumptions
from synthetic_work_economics.providers.base import ExecutionRecord


def _case(outcome: Outcome, case_id: str):
    return SimpleNamespace(case_id=case_id, outcome=outcome, quality_warning=None)


def test_failed_attempt_is_in_population_and_cost_numerator():
    cases = (
        _case(Outcome.CORRECTLY_ACCEPTED, "accepted"),
        _case(Outcome.CORRECTLY_ESCALATED, "escalated"),
        _case(Outcome.INCORRECTLY_ACCEPTED, "wrong-accept"),
    )
    summary = summarize_attempts(
        "agent-assisted", cases, attempted_count=4, technical_failure_count=1,
        known_cost_subtotal=Decimal("10.00"), total_workflow_cost=Decimal("10.00"),
        accepted_count=2,
    )
    assert summary.attempted_count == 4
    assert summary.completed_business_dispositions == 3
    assert summary.technical_failure_count == 1
    assert summary.total_workflow_cost == Decimal("10.00")
    assert summary.accepted_outcome_cost == Decimal("5.00")
    assert summary.cost_per_correctly_accepted == Decimal("10.00")
    assert summary.cost_per_correctly_dispositioned == Decimal("5.00")


def test_unknown_failed_attempt_cost_preserves_known_subtotal_and_blocks_ratios():
    cases = (
        _case(Outcome.CORRECTLY_ACCEPTED, "accepted"),
        _case(Outcome.CORRECTLY_ESCALATED, "escalated"),
        _case(Outcome.INCORRECTLY_ACCEPTED, "wrong-accept"),
    )
    summary = summarize_attempts(
        "agent-assisted", cases, attempted_count=4, technical_failure_count=1,
        known_cost_subtotal=Decimal("6.00"), total_workflow_cost=None,
        accepted_count=2,
    )
    assert summary.known_cost_subtotal == Decimal("6.00")
    assert summary.total_workflow_cost is None
    assert summary.accepted_outcome_cost is None
    assert summary.cost_per_correctly_accepted is None
    assert summary.cost_per_correctly_dispositioned is None
    assert summary.correctly_dispositioned_count == 2


def test_practice_rule_regressions_preserve_authored_edge_cases():
    invoices = load_practice_invoices()
    assert evaluate_invoice(invoices["practice-001"]).decision.value == "Accept"
    assert evaluate_invoice(invoices["practice-002"]).decision.value == "Accept"
    evaluation = evaluate_invoice(invoices["practice-003"])
    assert evaluation.identified_discrepancy_amount == Decimal("50.00")
    incorrect_accept = replace(output_from_evaluation(invoices["practice-003"], "manual", evaluation), decision=Decision.ACCEPT, primary_escalation_reason=None, secondary_escalation_reasons=())
    exposure = calculate_financial_exposure(invoices["practice-003"], evaluation, unsafe_approval=True)
    assert incorrect_accept.decision.value == "Accept"
    assert exposure.identified_discrepancy_amount == Decimal("50.00")
    assert exposure.realized_loss is None


def test_illustrative_profiles_are_explicit_and_unknown_models_remain_unpriced():
    identifiers = ("qwen2.5:1.5b", "qwen2.5:7b", "gemma3:1b", "gemma3:4b", "ministral-3:3b", "ministral-3:8b")
    profiles = [illustrative_profile(ModelIdentity(provider="ollama", model_name=name, digest="sha256:test")) for name in identifiers]
    assert all(profile is not None for profile in profiles)
    assert all(profile.is_illustrative for profile in profiles)
    assert profiles[0].input_rate_per_million_tokens == Decimal("0.10")
    assert "Illustrative" in profiles[0].notes
    unknown = ModelIdentity(provider="ollama", model_name="local-custom:latest")
    assert illustrative_profile(unknown) is None
    custom = illustrative_profile(unknown, custom=(Decimal("0"), Decimal("0")))
    assert custom is not None and custom.is_illustrative and custom.input_rate_per_million_tokens == 0


def test_session_timestamps_and_legacy_inference_are_reproducible():
    session = new_session("practice", ["a"], workflow_id="manual")
    assert session.created_at_utc is not None
    with tempfile.TemporaryDirectory() as directory:
        path = __import__("pathlib").Path(directory) / "session-legacy.json"
        path.write_text(json.dumps({"session_id": "session-legacy", "mode": "practice", "case_ids": ["a"], "presentation_order": ["a"], "completed": {"a": {"case_id": "a", "workflow_id": "manual", "decision": "Accept", "submitted_at_utc": "2026-12-24T12:00:00Z", "output": {}}}, "locked": False, "settings": {}}))
        loaded = WorkbenchStore(directory).load("session-legacy")
        assert loaded.created_at_utc == "2026-12-24T12:00:00Z"
        assert loaded.timestamps_inferred is True


def test_workflow_specific_sessions_do_not_cross_restore():
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        manual = new_session("practice", ["a"], workflow_id="manual")
        agent = new_session("practice", ["a"], workflow_id="agent-assisted")
        manual.record_decision(DecisionRecord("a", "manual", "Accept", "2026-12-24T12:00:00Z", {}))
        store.save(manual); store.save(agent)
        assert store.load(manual.session_id).workflow_id == "manual"
        assert store.load(agent.session_id).workflow_id == "agent-assisted"
        assert store.load(agent.session_id).completed == {}


def test_attempt_measurement_tracks_completeness_and_deduplicates_evidence():
    events = (
        EventLog("a", "agent-assisted", "model_execution_failed", "2026-12-24T12:00:00Z", processing_duration_ms="100", model_execution_duration_ms="90", input_tokens=10, output_tokens=None, inference_cost=None),
        EventLog("a", "agent-assisted", "model_execution_completed", "2026-12-24T12:01:00Z", processing_duration_ms="200", model_execution_duration_ms="180", input_tokens=10, output_tokens=20, inference_cost="0.01"),
    )
    measurement = reconstruct_measurement(events + (events[1],))
    assert measurement.attempt_count == 2
    assert measurement.measured_attempt_count == 1
    assert measurement.input_tokens == 20
    assert measurement.inference_cost == Decimal("0.01")
    assert measurement.inference_cost_complete is False
    assert workflow_cost(measurement, Decimal("60")) is None


def test_missing_purchase_order_control_failure_has_unknown_exposure_when_approved():
    invoice = load_practice_invoices()["practice-004"]
    evaluation = evaluate_invoice(invoice)
    exposure = calculate_financial_exposure(invoice, evaluation, unsafe_approval=True)
    assert evaluation.primary_reason.value == "BUSINESS_RULE_CONFLICT"
    assert exposure.invoice_total_value == Decimal("1440.00")
    assert exposure.identified_discrepancy_amount is None
    assert exposure.potential_exposure is None


def test_session_backend_rejects_cross_workflow_decisions_and_manual_attempts():
    from synthetic_work_economics.experiments.invoice_processing import ExecutionAttemptRecord
    manual = new_session("practice", ["a"], workflow_id="manual")
    agent = new_session("practice", ["a"], workflow_id="agent-assisted")
    decision = DecisionRecord("a", "agent-assisted", "Accept", "2026-12-24T12:00:00Z", {})
    with __import__("pytest").raises(ValueError):
        manual.record_decision(decision)
    with __import__("pytest").raises(ValueError):
        agent.record_decision(replace(decision, workflow_id="manual"))
    attempt = ExecutionAttemptRecord("attempt-1", "a", 1, "model", None, {}, "completed", None, "2026-12-24T12:00:00Z")
    with __import__("pytest").raises(ValueError):
        manual.record_attempt(attempt)
    agent.record_attempt(attempt)
    agent.record_decision(decision)


def test_workflow_identity_round_trips_with_session():
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = new_session("practice", ["a"], workflow_id="agent-assisted")
        restored = store.load(store.save(session).stem)
        assert restored.workflow_id == "agent-assisted"


def test_intentional_null_correction_does_not_fall_back_to_initial_value():
    invoice = load_practice_invoices()["practice-001"]
    initial = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
    reviewed_fields = dict(initial.fields)
    reviewed_fields["invoice_id"] = FieldState(FieldClassification.REQUIRED, Applicability.APPLICABLE, extracted=None, validated=None)
    reviewed = replace(initial, fields=reviewed_fields)
    first = WorkflowRun(invoice.case_id, "agent-assisted", initial, (EventLog(invoice.case_id, "agent-assisted", "input_received", "2026-12-24T00:00:00Z"),), initial_output=initial)
    final = AgentAssistedWorkflow(object()).review_existing(invoice, first, reviewed, timestamp_utc="2026-12-24T00:01:00Z")
    score = score_workflow_output(load_practice_references()[invoice.case_id], final.output, workflow_id="agent-assisted")
    assert final.output.fields["invoice_id"].reviewer_modified_set is True
    assert next(item for item in score.field_scores if item.field_name == "invoice_id").actual is None


def test_explicit_null_reviewer_marker_is_authoritative_after_restore_and_rescoring():
    invoice = load_practice_invoices()["practice-001"]
    initial = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
    original = initial.fields["invoice_id"]
    reviewed_fields = dict(initial.fields)
    reviewed_fields["invoice_id"] = replace(original, reviewer_modified=None, reviewer_modified_set=True)
    reviewed_fields["line_items[0].quantity"] = replace(initial.fields["line_items[0].quantity"], reviewer_modified=Decimal("0"), reviewer_modified_set=True)
    reviewed = replace(initial, fields=reviewed_fields)
    first = WorkflowRun(invoice.case_id, "agent-assisted", initial, (EventLog(invoice.case_id, "agent-assisted", "input_received", "2026-12-24T00:00:00Z"),), initial_output=initial)
    final = AgentAssistedWorkflow(object()).review_existing(invoice, first, reviewed, timestamp_utc="2026-12-24T00:01:00Z")
    payload = contract_to_dict(final.output)
    restored = contract_from_dict("workflow_output", payload)
    assert restored.fields["invoice_id"].reviewer_modified_set is True
    assert restored.fields["invoice_id"].reviewer_modified is None
    assert restored.fields["invoice_id"].validated is None
    # Numeric field values are canonicalized to decimal strings by the JSON contract.
    assert restored.fields["line_items[0].quantity"].validated == "0"
    score = score_workflow_output(load_practice_references()[invoice.case_id], restored, workflow_id="agent-assisted")
    assert next(item for item in score.field_scores if item.field_name == "invoice_id").actual is None
    assert next(item for item in score.field_scores if item.field_name == "line_items[0].quantity").actual == "0"


def test_application_revision_metadata_captures_clean_modified_archive_and_conflict_states():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.invalid"], cwd=root, check=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
        (root / "tracked.txt").write_text("initial\n")
        subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)
        clean = application_revision_metadata(str(root), {})
        assert clean["source"] == "git_repository" and clean["working_tree_status"] == "clean"
        (root / "tracked.txt").write_text("modified\n")
        modified = application_revision_metadata(str(root), {})
        assert modified["commit"] == clean["commit"] and modified["working_tree_status"] == "modified"
        supplied = application_revision_metadata(str(root / "archive"), {"SWE_APP_COMMIT": "release-abc", "SWE_APP_WORKTREE_STATUS": "clean"})
        assert supplied["commit"] == "release-abc" and supplied["source"] == "external_build_metadata"
        conflict = application_revision_metadata(str(root), {"SWE_APP_COMMIT": "different"})
        assert conflict["commit"] is None and conflict["source"] == "conflict"
    unavailable = application_revision_metadata("/path/without/repository", {})
    assert unavailable["commit"] is None and unavailable["working_tree_status"] == "unknown"


def test_review_interval_checkpoint_survives_reload_and_detects_tampering():
    session = new_session("practice", ["practice-001"], workflow_id="manual")
    session.checkpoint_review_interval("timer-a", "practice-001", "active", "15000", "2026-12-24T12:00:00Z")
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        restored = store.load(store.save(session).stem)
        assert verify_session_evidence(restored)["status"] == "verified"
        restored.checkpoint_review_interval("timer-a", "practice-001", "interrupted", "15000", "2026-12-24T12:01:00Z")
        assert restored.review_intervals["practice-001"][0]["status"] == "interrupted"
        assert verify_session_evidence(restored)["status"] == "verified"
        restored.review_intervals["practice-001"][0]["active_duration_ms"] = "999999"
        assert verify_session_evidence(restored)["status"] == "invalid"


def test_interruption_uncertainty_survives_resume_pause_refresh_and_completion():
    invoice = load_practice_invoices()["practice-001"]
    session = new_session("practice", [invoice.case_id], workflow_id="manual")
    session.settings["hourly_labor_rate"] = "60"
    session.checkpoint_review_interval("review-a", invoice.case_id, "active", "10000", "2026-12-26T12:00:00Z", "12000")
    session.checkpoint_review_interval("review-a", invoice.case_id, "interrupted", "10000", "2026-12-26T12:00:05Z", "12000")
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        store.save(session)
        session = store.load(session.session_id)
        session.checkpoint_review_interval("review-a", invoice.case_id, "active", "18000", "2026-12-26T12:01:00Z", "22000")
        session.checkpoint_review_interval("review-a", invoice.case_id, "paused", "20000", "2026-12-26T12:01:02Z", "25000")
        store.save(session)
        session = store.load(session.session_id)
        assert session.review_intervals[invoice.case_id][0]["elapsed_completeness"] == "unavailable"
        assert len(session.review_intervals[invoice.case_id][0]["interruption_history"]) == 1
    output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
    events = [EventLog(invoice.case_id, "manual", "input_received", "2026-12-26T12:00:00Z"), EventLog(invoice.case_id, "manual", "human_verification", "2026-12-26T12:01:00Z", processing_duration_ms="25000", active_human_effort_ms="20000", inference_cost="0", verification_events=1), EventLog(invoice.case_id, "manual", "final_disposition", "2026-12-26T12:01:01Z", final_disposition=output.decision), EventLog(invoice.case_id, "manual", "case_completed", "2026-12-26T12:01:02Z")]
    session.record_decision(DecisionRecord(invoice.case_id, "manual", output.decision.value, "2026-12-26T12:01:02Z", {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(output), "reviewed_output": contract_to_dict(output), "events": [contract_to_dict(event) for event in events]}))
    interval = session.review_intervals[invoice.case_id][0]
    assert interval["status"] == "completed"
    assert len(interval["interruption_history"]) == 1
    assert interval["effort_completeness"] == "partial"
    assert interval["elapsed_completeness"] == "unavailable"
    result = reconstruct_session_results(session, load_practice_references(), load_practice_invoices())[0]
    assert result.measurement.active_effort_completeness == "partial"
    assert result.measurement.elapsed_duration_completeness == "unavailable"
    assert workflow_cost(result.measurement, Decimal("60")) is None


def test_inference_cost_scenarios_are_explicit_and_never_fallback_or_hybrid():
    identity = ModelIdentity("ollama", "demo")
    profile = ModelCostProfile(identity, input_rate_per_million_tokens=Decimal("2"), output_rate_per_million_tokens=Decimal("4"), rate_source="preset", is_illustrative=True)
    record = ExecutionRecord("ollama", "demo", "demo", None, 100, 50, "provider_native", "provider_native", None, None, Decimal("2000"), None, "completed", "2026-12-24T00:00:00Z", "case", "run", pricing_input_rate_per_million=Decimal("2"), pricing_output_rate_per_million=Decimal("4"))
    compute = LocalComputeCostAssumptions(cost_per_second=Decimal("0.5"))
    assert inference_cost_from_record(record, compute, profile, "USD", "illustrative_token_pricing") == Decimal("0.0004")
    assert inference_cost_from_record(record, compute, profile, "USD", "local_compute_allocation") == Decimal("1.000")
    assert inference_cost_from_record(record, compute, profile, "USD", "unknown") is None
    missing_tokens = replace(record, input_tokens=None)
    assert inference_cost_from_record(missing_tokens, compute, profile, "USD", "illustrative_token_pricing") is None
    missing_duration = replace(record, total_duration_ms=None)
    assert inference_cost_from_record(missing_duration, compute, profile, "USD", "local_compute_allocation") is None
    zero_compute = LocalComputeCostAssumptions(cost_per_second=Decimal("0"))
    assert inference_cost_from_record(record, zero_compute, None, "USD", "local_compute_allocation") == Decimal("0.000")


def test_session_store_rejects_stale_decisions_and_attempt_overwrites():
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        original = new_session("practice", ["a", "b"], workflow_id="agent-assisted")
        store.save(original)
        tab_a = store.load(original.session_id)
        tab_b = store.load(original.session_id)
        tab_a.record_attempt(ExecutionAttemptRecord("attempt-a", "a", 1, "model", "digest", {}, "error", "timeout", "2026-12-26T00:00:00Z", {"source_invoice": {"case_id": "a"}}))
        store.save(tab_a)
        tab_b.record_attempt(ExecutionAttemptRecord("attempt-b", "b", 1, "model", "digest", {}, "error", "timeout", "2026-12-26T00:00:01Z", {"source_invoice": {"case_id": "b"}}))
        with pytest.raises(SessionConflictError):
            store.save(tab_b)
        latest = store.load(original.session_id)
        assert set(latest.execution_attempts) == {"a"}
        decision_tab_a = store.load(original.session_id)
        decision_tab_b = store.load(original.session_id)
        decision_tab_a.record_decision(DecisionRecord("a", "agent-assisted", "Escalate", "2026-12-26T00:01:00Z", {"source_invoice": {"case_id": "a"}}))
        store.save(decision_tab_a)
        decision_tab_b.record_decision(DecisionRecord("a", "agent-assisted", "Accept", "2026-12-26T00:01:01Z", {"source_invoice": {"case_id": "a"}}))
        with pytest.raises(SessionConflictError):
            store.save(decision_tab_b)
        assert store.load(original.session_id).completed["a"].decision == "Escalate"
        with pytest.raises(ValueError):
            decision_tab_a.record_decision(DecisionRecord("a", "agent-assisted", "Accept", "2026-12-26T00:02:00Z", {}))


def test_session_store_keeps_old_record_when_atomic_replace_fails_and_accepts_sequential_saves():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = new_session("practice", ["a"], workflow_id="manual")
        store.save(session)
        loaded = store.load(session.session_id)
        loaded.settings["note"] = "valid sequential update"
        store.save(loaded)
        durable_before = (Path(directory) / f"{session.session_id}.json").read_bytes()
        newer = store.load(session.session_id)
        newer.settings["note"] = "must not replace"
        with patch("synthetic_work_economics.experiments.invoice_processing.workbench.os.replace", side_effect=OSError("simulated disk fault")):
            with pytest.raises(OSError):
                store.save(newer)
        assert (Path(directory) / f"{session.session_id}.json").read_bytes() == durable_before
        assert store.load(session.session_id).settings["note"] == "valid sequential update"


def test_session_constructor_and_restoration_reject_duplicate_or_mismatched_presentation_order():
    with pytest.raises(ValueError):
        new_session("practice", ["a", "b"], presentation_order=["a", "a"])
    with pytest.raises(ValueError):
        new_session("practice", ["a", "b"], presentation_order=["a"])
    with pytest.raises(ValueError):
        new_session("practice", ["a"], presentation_order=["a", "extra"])
    with tempfile.TemporaryDirectory() as directory:
        bad_data = {"session_id": "bad", "mode": "practice", "case_ids": ["a", "b"], "presentation_order": ["a", "a"], "completed": {}, "settings": {}}
        (Path(directory) / "bad.json").write_text(json.dumps(bad_data))
        with pytest.raises(ValueError):
            WorkbenchStore(directory).load("bad")


def test_session_evidence_fingerprints_detect_tampering_and_keep_legacy_explicit():
    session = new_session("practice", ["a"], workflow_id="agent-assisted")
    session.settings.update({"timeout_seconds": 180})
    session.record_attempt(ExecutionAttemptRecord("attempt-a", "a", 1, "model", "digest", {"timeout_seconds": 180}, "error", "timeout", "2026-12-24T12:00:00Z", {"raw_response": None, "source_invoice": {"case_id": "a"}}))
    session.record_decision(DecisionRecord("a", "agent-assisted", "Escalate", "2026-12-24T12:01:00Z", {"terminal_status": "technical_failure", "source_invoice": {"case_id": "a"}}))
    assert verify_session_evidence(session)["status"] == "verified"
    with tempfile.TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        restored = store.load(store.save(session).stem)
        assert verify_session_evidence(restored)["status"] == "verified"
    session.execution_attempts["a"][0]["payload"]["raw_response"] = "changed"
    assert verify_session_evidence(session)["status"] == "invalid"
    assert any("attempt evidence fingerprint mismatch" in item for item in verify_session_evidence(session)["problems"])
    legacy = new_session("practice", ["b"], workflow_id="manual")
    legacy.record_decision(DecisionRecord("b", "manual", "Accept", "2026-12-24T12:00:00Z", {"source_invoice": {"case_id": "b"}}))
    legacy.configuration_sha256 = None
    legacy.completed["b"] = replace(legacy.completed["b"], evidence_sha256=None)
    assert verify_session_evidence(legacy)["status"] == "legacy_uncommitted"
