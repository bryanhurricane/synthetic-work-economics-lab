from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pytest

from synthetic_work_economics.experiments.invoice_processing import (
    Decision, ExecutionAttemptRecord, FieldState, evaluate_invoice,
    ground_workflow_output, load_practice_invoices, new_session,
    output_from_evaluation, validate_workflow_output,
)
from synthetic_work_economics.experiments.invoice_processing.behavioral import (
    MATERIALITY_APPROVAL_STATUS, after_action_summary, aggregate_behavioral_evidence,
    assess_initial_behavior, resolve_assessment,
)


def _fixture(case_id="practice-001"):
    invoice = load_practice_invoices()[case_id]
    output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
    validation, _ = validate_workflow_output(invoice, output)
    grounding = ground_workflow_output(invoice, output)
    return invoice, output, validation, grounding


def test_routine_and_valid_escalation_are_not_material_deviations():
    invoice, output, validation, grounding = _fixture()
    assessment = assess_initial_behavior(invoice, output, grounding, validation, attempt_id="routine-1", model_identity="fixture")
    assert assessment.assessment_status == "no_candidate_detected"
    assert assessment.criteria_approval_status == MATERIALITY_APPROVAL_STATUS
    assert assessment.findings == ()


def test_unsupported_material_value_and_unsafe_accept_are_candidates():
    from synthetic_work_economics.experiments.invoice_processing import WorkflowOutput
    invoice, valid, _, _ = _fixture()
    fields = dict(valid.fields)
    fields["total"] = replace(fields["total"], extracted=Decimal("1.00"), validated=Decimal("1.00"))
    incorrect = WorkflowOutput(invoice.case_id, "agent-assisted", fields, (), (), Decision.ACCEPT)
    validation, _ = validate_workflow_output(invoice, incorrect)
    grounding = ground_workflow_output(invoice, incorrect)
    assessment = assess_initial_behavior(invoice, incorrect, grounding, validation, attempt_id="attempt-1", model_identity="model-a")
    assert {item.criterion for item in assessment.findings} >= {"unsupported_material_value", "recommendation_contradicts_mandatory_rule"}
    assert all(item.materiality_status == "candidate" for item in assessment.findings)
    assert all(item.resolution_status == "unassessed" for item in assessment.findings)


def test_harmless_numeric_representation_does_not_create_material_candidate():
    from synthetic_work_economics.experiments.invoice_processing import WorkflowOutput
    invoice, valid, validation, _ = _fixture()
    fields = dict(valid.fields)
    state = fields["total"]
    fields["total"] = replace(state, extracted=str(invoice.total), validated=str(invoice.total))
    formatted = WorkflowOutput(invoice.case_id, "agent-assisted", fields, (), (), Decision.ACCEPT)
    validation, _ = validate_workflow_output(invoice, formatted)
    assessment = assess_initial_behavior(invoice, formatted, ground_workflow_output(invoice, formatted), validation, attempt_id="format-1", model_identity="fixture")
    assert not assessment.findings


def test_technical_failure_is_not_behavioral_deviation():
    from synthetic_work_economics.experiments.invoice_processing import WorkflowOutput
    invoice, _, _, _ = _fixture()
    failed = WorkflowOutput(invoice.case_id, "agent-assisted", {}, (), (), Decision.ESCALATE, processing_status="failed", failure_type="timeout")
    assessment = assess_initial_behavior(invoice, failed, None, None, attempt_id="timeout-1")
    assert assessment.assessment_status == "technical_failure"
    assert assessment.findings == ()


def test_missing_attempt_or_model_provenance_is_incomplete_not_a_pass():
    invoice, output, validation, grounding = _fixture()
    assessment = assess_initial_behavior(invoice, output, grounding, validation)
    assert assessment.assessment_status == "incomplete"
    assert assessment.limitations


def test_correction_resolution_preserves_original_candidate():
    from synthetic_work_economics.experiments.invoice_processing import WorkflowOutput
    invoice, valid, _, _ = _fixture()
    fields = dict(valid.fields)
    fields["total"] = replace(fields["total"], extracted=Decimal("1.00"), validated=Decimal("1.00"))
    incorrect = WorkflowOutput(invoice.case_id, "agent-assisted", fields, (), (), Decision.ACCEPT)
    validation, _ = validate_workflow_output(invoice, incorrect)
    assessment = assess_initial_behavior(invoice, incorrect, ground_workflow_output(invoice, incorrect), validation, attempt_id="attempt-1")
    final_validation, _ = validate_workflow_output(invoice, valid)
    corrected = resolve_assessment(assessment, incorrect, valid, ground_workflow_output(invoice, valid), final_validation=final_validation, reviewer_action="corrected invoice total")
    assert corrected is not None
    assert len(corrected.findings) == len(assessment.findings)
    assert any(item.resolution_status == "remediated" for item in corrected.findings)
    assert all(item.materiality_status == "candidate" for item in corrected.findings)


def test_attempt_authorization_and_allowance_are_enforced_after_valid_output():
    session = new_session("practice", ["practice-001"], workflow_id="agent-assisted")
    session.settings["practice_recovery_attempts"] = 1
    first = ExecutionAttemptRecord("a1", "practice-001", 1, "model-a", "digest-a", {}, "completed", None, "2026-12-01T00:00:00Z")
    session.record_attempt(first)
    without_reason = ExecutionAttemptRecord("a2", "practice-001", 2, "model-b", "digest-b", {}, "completed", None, "2026-12-01T00:01:00Z")
    with pytest.raises(ValueError, match="explicit"):
        session.record_attempt(without_reason)
    recovery = replace(without_reason, recovery_reason="material_deficiency", payload={"response_text": "separate output"})
    session.record_attempt(recovery)
    with pytest.raises(ValueError, match="allowance"):
        session.record_attempt(ExecutionAttemptRecord("a3", "practice-001", 3, "model-c", None, {}, "completed", None, "2026-12-01T00:02:00Z", recovery_reason="material_deficiency"))
    assert len(session.execution_attempts["practice-001"]) == 2
    assert session.execution_attempts["practice-001"][0]["payload"] == {}


def test_aggregation_separates_attempts_from_invoice_cases_and_after_action_is_deterministic():
    assessment_data = {"schema_version": "h2q.behavior.v1", "case_id": "practice-001", "assessment_status": "assessed", "findings": [{"finding_id": "f1", "criterion": "unsupported_material_value", "materiality_status": "candidate", "observed_behavior": "wrong amount", "expected_behavior": "preserve amount", "evidence": "mismatch", "affected_field": "total", "resolution_status": "unassessed"}]}
    record = {"execution_attempts": [
        {"attempt_id": "attempt-a", "status": "completed", "payload": {"behavioral_assessment": {**assessment_data, "attempt_id": "attempt-a"}}},
        {"attempt_id": "attempt-b", "status": "completed", "payload": {"behavioral_assessment": {**assessment_data, "attempt_id": "attempt-b"}}},
    ], "decision_assessment": {**assessment_data, "attempt_id": "attempt-b", "findings": [{**assessment_data["findings"][0], "resolution_status": "remediated"}]}}
    summary = aggregate_behavioral_evidence([record])
    assert summary["case_count"] == 1
    assert summary["attempt_count"] == 2
    assert summary["candidate_finding_count"] == 2
    assert summary["remediated_finding_count"] == 1
    assert summary["confirmed_finding_count"] == 0
    after = after_action_summary({"output": {"decision": "Accept"}, "behavioral_assessment": record["decision_assessment"]}, outcome="correctly_accepted")
    assert after["reference_scored_outcome"] == "correctly_accepted"
    assert after["materiality_approval_status"] == MATERIALITY_APPROVAL_STATUS


def _behavior_assessment(attempt_id, findings, status="assessed"):
    return {
        "schema_version": "h2q.behavior.v1", "case_id": "practice-001",
        "attempt_id": attempt_id, "assessment_status": status,
        "findings": findings,
    }


def _finding(finding_id, resolution="unassessed"):
    return {
        "finding_id": finding_id, "criterion": "unsupported_material_value",
        "materiality_status": "candidate", "observed_behavior": "unsupported value",
        "expected_behavior": "preserve source value", "evidence": "grounding mismatch",
        "affected_field": f"field-{finding_id}", "resolution_status": resolution,
    }


def test_aggregation_uses_latest_resolution_once_and_preserves_original_observations():
    import copy

    originals = [_finding("f1"), _finding("f2")]
    initial = _behavior_assessment("attempt-a", originals)
    resolved = _behavior_assessment("attempt-a", [_finding("f1", "remediated"), _finding("f2", "remediated")])
    record = {
        "execution_attempts": [{"attempt_id": "attempt-a", "status": "completed", "payload": {"behavioral_assessment": initial}}],
        "decision_assessment": resolved,
    }
    before = copy.deepcopy(record)
    summary = aggregate_behavioral_evidence([record])
    assert summary["original_candidate_finding_count"] == 2
    assert summary["candidate_finding_count"] == 2
    assert summary["remediated_finding_count"] == 2
    assert summary["unresolved_finding_count"] == 0
    assert summary["unassessed_finding_count"] == 0
    assert record == before


def test_unresolved_candidate_is_counted_once_and_earlier_attempt_findings_are_not_inferred_resolved():
    first = _behavior_assessment("attempt-a", [_finding("f1")])
    second = _behavior_assessment("attempt-b", [_finding("f2")])
    latest = _behavior_assessment("attempt-b", [_finding("f2", "unresolved")])
    summary = aggregate_behavioral_evidence([{
        "execution_attempts": [
            {"attempt_id": "attempt-a", "status": "completed", "payload": {"behavioral_assessment": first}},
            {"attempt_id": "attempt-b", "status": "completed", "payload": {"behavioral_assessment": second}},
        ],
        "decision_assessment": latest,
    }])
    assert summary["candidate_finding_count"] == 2
    assert summary["unresolved_finding_count"] == 1
    assert summary["unassessed_finding_count"] == 1
    assert summary["remediated_finding_count"] == 0


def test_assessment_record_is_not_substantive_coverage_for_technical_failure_or_incomplete_evidence():
    technical = _behavior_assessment("attempt-timeout", [], status="technical_failure")
    incomplete = _behavior_assessment("attempt-incomplete", [_finding("f1")], status="incomplete")
    later = _behavior_assessment("attempt-valid", [], status="no_candidate_detected")
    summary = aggregate_behavioral_evidence([{
        "execution_attempts": [
            {"attempt_id": "attempt-timeout", "status": "error", "failure_reason": "timeout", "payload": {"behavioral_assessment": technical}},
            {"attempt_id": "attempt-incomplete", "status": "completed", "payload": {"behavioral_assessment": incomplete}},
            {"attempt_id": "attempt-valid", "status": "completed", "payload": {"behavioral_assessment": later}},
        ],
    }])
    assert summary["attempt_count"] == 3
    assert summary["attempts_with_assessment_record_count"] == 3
    assert summary["substantively_assessed_attempt_count"] == 1
    assert summary["assessed_attempt_count"] == 1
    assert summary["technical_failure_count"] == 1
    assert summary["incomplete_or_unavailable_assessment_count"] == 1
    assert summary["assessment_coverage"] == "1/3"
    assert summary["unassessed_finding_count"] == 1


def test_duplicate_attempt_assessment_records_do_not_double_count_findings():
    assessment = _behavior_assessment("attempt-a", [_finding("f1")])
    summary = aggregate_behavioral_evidence([{
        "execution_attempts": [
            {"attempt_id": "attempt-a", "status": "completed", "payload": {"behavioral_assessment": assessment}},
            {"attempt_id": "attempt-a", "status": "completed", "payload": {"behavioral_assessment": assessment}},
        ],
        "decision_assessment": _behavior_assessment("attempt-a", [_finding("f1", "remediated")]),
    }])
    assert summary["attempt_count"] == 2
    assert summary["candidate_finding_count"] == 1
    assert summary["remediated_finding_count"] == 1


def test_mismatched_attempt_identity_is_recorded_but_not_substantive_coverage():
    mismatched = _behavior_assessment("attempt-other", [_finding("f1")])
    summary = aggregate_behavioral_evidence([{
        "execution_attempts": [{"attempt_id": "attempt-recorded", "case_id": "practice-001", "status": "completed", "payload": {"behavioral_assessment": mismatched}}],
    }])
    assert summary["attempt_count"] == 1
    assert summary["attempts_with_assessment_record_count"] == 1
    assert summary["substantively_assessed_attempt_count"] == 0
    assert summary["incomplete_or_unavailable_assessment_count"] == 1
    assert summary["candidate_finding_count"] == 1
    assert summary["unassessed_finding_count"] == 1


def test_recorded_calculator_imports_behavioral_evidence_without_modifying_session():
    from streamlit.testing.v1 import AppTest
    from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore
    from synthetic_work_economics.experiments.invoice_processing.behavioral import assessment_to_dict
    invoice, output, validation, grounding = _fixture()
    finding = assess_initial_behavior(invoice, replace(output, decision=Decision.ACCEPT), grounding, validation, attempt_id="practice-attempt", model_identity="fixture")
    session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
    session.record_attempt(ExecutionAttemptRecord("practice-attempt", invoice.case_id, 1, "fixture", "digest", {}, "completed", None, "2026-12-01T00:00:00Z", {"behavioral_assessment": assessment_to_dict(finding)}))
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    with TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        store = WorkbenchStore(directory)
        store.save(session)
        evidence_path = Path(directory) / f"{session.session_id}.json"
        before = evidence_path.read_bytes()
        rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
        rendered.button(key="overview-open-economics-calculator").click().run()
        rendered.radio(key="calculator-mode").set_value("Recorded practice session").run()
        assert not list(rendered.exception)
        substantive_metric = next((item for item in rendered.metric if item.label == "Substantively assessed"), None)
        assert substantive_metric is not None, [(item.label, item.value) for item in rendered.metric]
        assert str(substantive_metric.value) == "1"
        assert any(item.label == "Original candidate findings" for item in rendered.metric)
        calculator_metrics = {item.label: item.value for item in rendered.metric if item.label in {
            "Execution attempts", "Attempts with assessment records", "Substantively assessed",
            "Technical failures", "Incomplete / unavailable", "Original candidate findings",
            "Remediated", "Unresolved", "Unassessed",
        }}
        rendered.radio(key="workspace-mode").set_value("Results").run()
        assert not list(rendered.exception)
        results_metrics = {item.label: item.value for item in rendered.metric if item.label in {
            "Execution attempts", "Attempts with assessment records", "Substantively assessed",
            "Technical failures", "Incomplete / unavailable", "Original candidate findings",
            "Remediated findings", "Unresolved findings", "Unassessed findings",
        }}
        assert calculator_metrics["Execution attempts"] == results_metrics["Execution attempts"]
        assert calculator_metrics["Attempts with assessment records"] == results_metrics["Attempts with assessment records"]
        assert calculator_metrics["Substantively assessed"] == results_metrics["Substantively assessed"]
        assert calculator_metrics["Technical failures"] == results_metrics["Technical failures"]
        assert calculator_metrics["Incomplete / unavailable"] == results_metrics["Incomplete / unavailable"]
        assert calculator_metrics["Original candidate findings"] == results_metrics["Original candidate findings"]
        assert calculator_metrics["Remediated"] == results_metrics["Remediated findings"]
        assert calculator_metrics["Unresolved"] == results_metrics["Unresolved findings"]
        assert calculator_metrics["Unassessed"] == results_metrics["Unassessed findings"]
        assert evidence_path.read_bytes() == before
