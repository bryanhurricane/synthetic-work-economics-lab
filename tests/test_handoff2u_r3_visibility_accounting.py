"""Source visibility and live model-execution accounting regressions."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from synthetic_work_economics.economics.workbench import _recorded
from synthetic_work_economics.experiments.invoice_processing import (
    Decision,
    DecisionRecord,
    EventLog,
    ExecutionAttemptRecord,
    ManualWorkflow,
    contract_to_dict,
    derived_measurement_export,
    evaluate_invoice,
    load_practice_invoices,
    load_practice_references,
    new_session,
    output_from_evaluation,
    reconstruct_session_economics,
    reconstruct_session_results,
)
from synthetic_work_economics.experiments.invoice_processing.contracts import WorkflowOutput


STAMP = "2026-12-26T13:00:00Z"


class _Context:
    def __init__(self, owner):
        self.owner = owner

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def metric(self, label, value, **kwargs):
        if hasattr(self.owner, "metrics"):
            self.owner.metrics.append((label, value))

    def number_input(self, label, value=0, **kwargs):
        return value

    def selectbox(self, label, options, **kwargs):
        return options[kwargs.get("index", 0)]


class _CalculatorUI:
    def __init__(self):
        self.session_state = {}
        self.metrics = []
        self.downloads = []

    def selectbox(self, label, options, **kwargs):
        return options[kwargs.get("index", 0)]

    def button(self, *args, **kwargs):
        return False

    def markdown(self, *args, **kwargs):
        pass

    def caption(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def write(self, *args, **kwargs):
        pass

    def columns(self, count):
        return [_Context(self) for _ in range(count)]

    def expander(self, *args, **kwargs):
        return _Context(self)

    def download_button(self, *args, **kwargs):
        self.downloads.append((args, kwargs))


class _SourceUI:
    def __init__(self):
        self.writes = []

    def subheader(self, *args, **kwargs):
        pass

    def caption(self, *args, **kwargs):
        pass

    def dataframe(self, *args, **kwargs):
        pass

    def columns(self, count):
        return [_Context(self) for _ in range(count)]

    def metric(self, *args, **kwargs):
        pass

    def expander(self, *args, **kwargs):
        return _Context(self)

    def write(self, *args, **kwargs):
        self.writes.append(" ".join(str(item) for item in args))

    def markdown(self, *args, **kwargs):
        self.writes.append(" ".join(str(item) for item in args))

    def json(self, *args, **kwargs):
        pass


def _complete_record(session, invoice, output, events, *, terminal_status=None, effort=Decimal("1000")):
    session.checkpoint_review_interval(f"review-{invoice.case_id}", invoice.case_id, "completed", str(effort), STAMP, "1000")
    payload = {
        "source_invoice": contract_to_dict(invoice),
        "reviewed_output": contract_to_dict(output),
        "events": [contract_to_dict(event) for event in events],
    }
    if terminal_status:
        payload["terminal_status"] = terminal_status
    session.record_decision(DecisionRecord(invoice.case_id, session.workflow_id, output.decision.value, STAMP, payload))


def _model_event(invoice, *, failed=False, inference=Decimal("0.01")):
    return EventLog(
        invoice.case_id, "agent-assisted",
        "model_execution_failed" if failed else "model_execution_completed", STAMP,
        processing_duration_ms="10", model_execution_duration_ms="10",
        input_tokens=10, output_tokens=10, inference_cost=inference,
    )


def _record_attempt(session, invoice, sequence, *, failed=False, recovery=False, inference=Decimal("0.01")):
    event = replace(_model_event(invoice, failed=failed, inference=inference), timestamp_utc=f"2026-12-26T13:00:0{sequence}Z")
    output = WorkflowOutput(invoice.case_id, "agent-assisted", {}, (), (), Decision.ESCALATE, None, (), {}, "failed", "timeout") if failed else output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
    session.record_attempt(ExecutionAttemptRecord(
        f"{invoice.case_id}-attempt-{sequence}", invoice.case_id, sequence,
        f"model-{sequence}", f"digest-{sequence}", {"timeout_seconds": 180},
        "failed" if failed else "completed", "timeout" if failed else None, event.timestamp_utc,
        {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(output), "events": [contract_to_dict(event)]},
        recovery_reason="technical_failure" if recovery else None,
    ))
    return event, output


def _manual_session():
    invoices = load_practice_invoices()
    selected = list(invoices.values())
    session = new_session("practice", [item.case_id for item in selected], workflow_id="manual")
    session.settings.update(hourly_labor_rate="60", currency="USD")
    for invoice in selected:
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc=STAMP, human_effort_ms=Decimal("1000"))
        _complete_record(session, invoice, run.output, run.events)
    return session, load_practice_references(), {item.case_id: item for item in selected}


def _agent_session(*, recovery=False, terminal_failure=False):
    invoices = load_practice_invoices()
    if recovery or terminal_failure:
        selected = [invoices["practice-001"]]
    else:
        selected = list(invoices.values())
    session = new_session("practice", [item.case_id for item in selected], workflow_id="agent-assisted")
    session.settings.update(hourly_labor_rate="60", inference_cost_basis="unknown", currency="USD")
    for invoice in selected:
        if recovery or terminal_failure:
            failed_event, _ = _record_attempt(session, invoice, 1, failed=True)
            if recovery:
                success_event, output = _record_attempt(session, invoice, 2, recovery=True)
                final_events = [EventLog(invoice.case_id, "agent-assisted", "human_verification", STAMP, active_human_effort_ms=Decimal("1000"), verification_events=1)]
                _complete_record(session, invoice, output, final_events)
            else:
                _record_attempt(session, invoice, 2, failed=True, recovery=True)
                output = WorkflowOutput(invoice.case_id, "agent-assisted", {}, (), (), Decision.ESCALATE, None, (), {}, "failed", "timeout")
                final_events = [EventLog(invoice.case_id, "agent-assisted", "failure_handled", STAMP, active_human_effort_ms=Decimal("1000"))]
                _complete_record(session, invoice, output, final_events, terminal_status="technical_failure")
            continue
        event, output = _record_attempt(session, invoice, 1)
        final_events = [EventLog(invoice.case_id, "agent-assisted", "human_verification", STAMP, active_human_effort_ms=Decimal("1000"), verification_events=1)]
        _complete_record(session, invoice, output, final_events)
    return session, load_practice_references(), {item.case_id: item for item in selected}


def _demonstration_session():
    invoices = load_practice_invoices()
    selected = list(invoices.values())
    session = new_session("demonstration", [item.case_id for item in selected], workflow_id="agent-assisted")
    session.settings.update(hourly_labor_rate="60", currency="USD")
    for invoice in selected:
        output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        events = [EventLog(invoice.case_id, "agent-assisted", "input_received", STAMP), EventLog(invoice.case_id, "agent-assisted", "human_verification", STAMP, active_human_effort_ms=Decimal("1000"), verification_events=1)]
        _complete_record(session, invoice, output, events)
    return session, load_practice_references(), {item.case_id: item for item in selected}


def test_source_po_identifier_and_requirement_are_separate_for_all_source_states_and_workflows():
    base = load_practice_invoices()["practice-001"]
    variants = (
        (replace(base, total=Decimal("250.00"), purchase_order_id="PO-0005"), "PO-0005", "Not required under the controlled $1,000.00 threshold"),
        (replace(base, total=Decimal("250.00"), purchase_order_id=None), "Not provided", "Not required under the controlled $1,000.00 threshold"),
        (replace(base, total=Decimal("1200.00"), purchase_order_id="PO-0005"), "PO-0005", "Required under the controlled $1,000.00 threshold; source identifier is present"),
        (replace(base, total=Decimal("1200.00"), purchase_order_id=None), "Not provided", "Required under the controlled $1,000.00 threshold; source identifier is not provided"),
        (replace(base, total=None, purchase_order_id="PO-0005"), "PO-0005", "Applicability unknown because the invoice total is not provided"),
        (replace(base, total=None, purchase_order_id=None), "Not provided", "Applicability unknown because the invoice total is not provided"),
    )
    for workflow in ("manual", "agent-assisted"):
        for invoice, expected_po, expected_requirement in variants:
            ui = _SourceUI()
            app._render_source(ui, invoice)
            visible = " ".join(ui.writes)
            assert f"Purchase order: {expected_po}" in visible
            assert expected_requirement in visible


def test_manual_and_prerecorded_demonstration_have_zero_live_model_attempts():
    for session_factory, mode in ((_manual_session, "manual"), (_demonstration_session, "demonstration")):
        session, references, invoices = session_factory()
        snapshot = reconstruct_session_economics(session, references, invoices)
        assert snapshot["case_count"] == 4
        assert snapshot["cases_attempted"] == 4
        assert snapshot["completed_dispositions"] == 4
        assert snapshot["model_execution_attempts"] == 0
        assert snapshot["failed_model_attempts"] == 0
        assert snapshot["recovery_attempt_count"] == 0
        assert snapshot["prerecorded_output_count"] == (4 if mode == "demonstration" else 0)
        assert snapshot["total_workflow_cost"] is not None
        if mode == "demonstration":
            assert snapshot["known_inference_cost"] == Decimal("0")
            assert snapshot["measurement_completeness"]["inference_cost"] is True
        assert all(result.attempt_count == 0 for result in reconstruct_session_results(session, references, invoices))


def test_four_agent_cases_count_one_execution_each_and_keep_case_economics_separate():
    session, references, invoices = _agent_session()
    snapshot = reconstruct_session_economics(session, references, invoices)
    assert snapshot["case_count"] == snapshot["cases_attempted"] == 4
    assert snapshot["completed_dispositions"] == 4
    assert snapshot["model_execution_attempts"] == 4
    assert snapshot["failed_model_attempts"] == 0
    assert snapshot["recovery_attempt_count"] == 0
    assert snapshot["known_inference_cost"] == Decimal("0.04")
    assert snapshot["total_workflow_cost"] == Decimal("0.04") + snapshot["known_labor_cost"]
    assert snapshot["cost_per_correctly_dispositioned"] == snapshot["total_workflow_cost"] / Decimal("4")
    exported = derived_measurement_export(session, references, invoices)
    assert sum(item["model_execution_attempt_count"] for item in exported) == 4
    assert sum(item["failed_model_attempt_count"] for item in exported) == 0


def test_failed_initial_and_successful_recovery_count_two_executions_once_per_invoice():
    session, references, invoices = _agent_session(recovery=True)
    snapshot = reconstruct_session_economics(session, references, invoices)
    case = reconstruct_session_results(session, references, invoices)[0]
    assert snapshot["case_count"] == snapshot["cases_attempted"] == 1
    assert snapshot["model_execution_attempts"] == 2
    assert snapshot["failed_model_attempts"] == 1
    assert snapshot["recovery_attempt_count"] == 1
    assert snapshot["completed_dispositions"] == snapshot["correctly_dispositioned_count"] == 1
    assert case.attempt_count == 2 and case.failed_attempt_count == 1 and case.recovery_attempt_count == 1
    assert snapshot["known_inference_cost"] == Decimal("0.02")
    assert snapshot["total_workflow_cost"] == Decimal("0.02") + snapshot["known_labor_cost"]
    exported = derived_measurement_export(session, references, invoices)[0]
    assert (exported["model_execution_attempt_count"], exported["failed_model_attempt_count"], exported["recovery_attempt_count"]) == (2, 1, 1)


def test_two_failed_executions_terminal_close_count_cost_but_not_disposition():
    session, references, invoices = _agent_session(terminal_failure=True)
    snapshot = reconstruct_session_economics(session, references, invoices)
    case = reconstruct_session_results(session, references, invoices)[0]
    assert snapshot["case_count"] == snapshot["cases_attempted"] == 1
    assert snapshot["model_execution_attempts"] == 2
    assert snapshot["failed_model_attempts"] == 2
    assert snapshot["recovery_attempt_count"] == 1
    assert snapshot["completed_dispositions"] == snapshot["correctly_dispositioned_count"] == 0
    assert case.score is None
    assert snapshot["known_inference_cost"] == Decimal("0.02")
    assert snapshot["total_workflow_cost"] == Decimal("0.02") + snapshot["known_labor_cost"]
    assert snapshot["cost_per_correctly_dispositioned"] is None


def test_missing_agent_execution_evidence_is_unknown_not_confirmed_zero():
    invoices = load_practice_invoices()
    invoice = invoices["practice-001"]
    session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
    output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
    _complete_record(session, invoice, output, [EventLog(invoice.case_id, "agent-assisted", "input_received", STAMP)])
    result = reconstruct_session_results(session, load_practice_references(), {invoice.case_id: invoice})[0]
    snapshot = reconstruct_session_economics(session, load_practice_references(), {invoice.case_id: invoice})
    assert result.attempt_count is None
    assert result.failed_attempt_count is None
    assert snapshot["model_execution_attempts"] is None
    assert snapshot["measurement_completeness"]["model_execution_attempts"] is False


def test_not_started_agent_case_has_confirmed_zero_execution_attempts():
    invoice = load_practice_invoices()["practice-001"]
    session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
    result = reconstruct_session_results(session, load_practice_references(), {invoice.case_id: invoice})[0]
    assert result.case_state == "not_started"
    assert (result.attempt_count, result.failed_attempt_count, result.recovery_attempt_count) == (0, 0, 0)


def test_recorded_calculator_json_exports_explicit_counts_for_all_execution_scenarios():
    scenarios = (
        (_manual_session, (4, 4, 0, 0, 0, 0)),
        (_demonstration_session, (4, 4, 0, 0, 0, 4)),
        (_agent_session, (4, 4, 4, 0, 0, 0)),
        (lambda: _agent_session(recovery=True), (1, 1, 2, 1, 1, 0)),
        (lambda: _agent_session(terminal_failure=True), (1, 0, 2, 2, 1, 0)),
    )
    for fixture, expected in scenarios:
        session, references, invoices = fixture()
        ui = _CalculatorUI()
        _recorded(ui, [session], references, invoices, lambda item: item.session_id, lambda value: str(value), lambda value, currency: str(value))
        assert len(ui.downloads) == 1
        payload = json.loads(ui.downloads[0][0][1])["modeled_outputs"]
        actual = (
            payload["cases_attempted"], payload["completed_dispositions"],
            payload["model_execution_attempts"], payload["failed_model_attempts"],
            payload["recovery_attempts"], payload["prerecorded_output_count"],
        )
        assert actual == expected
        snapshot = reconstruct_session_economics(session, references, invoices)
        assert Decimal(payload["recorded_total_workflow_cost"]) == snapshot["total_workflow_cost"]
        assert Decimal(payload["alternative_total_cost"]) == snapshot["total_workflow_cost"]
        if snapshot["cost_per_correctly_dispositioned"] is None:
            assert payload["cost_per_correctly_dispositioned"] is None
        else:
            assert Decimal(payload["cost_per_correctly_dispositioned"]) == snapshot["cost_per_correctly_dispositioned"]


def test_streamlit_results_and_calculator_show_manual_cases_without_model_attempts():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from streamlit.testing.v1 import AppTest
    from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore

    session, _, _ = _manual_session()
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    with TemporaryDirectory() as workbench, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "0", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        WorkbenchStore(workbench).save(session)
        rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
        rendered.radio(key="workspace-mode").set_value("Results").run()
        assert not list(rendered.exception)
        result_metrics = {item.label: str(item.value) for item in rendered.metric}
        assert result_metrics["Cases attempted"] == "4"
        assert result_metrics["Model execution attempts"] == "0"
        assert result_metrics["Recovery attempts"] == "0"

        rendered.radio(key="workspace-mode").set_value("Economics Calculator").run()
        rendered.radio(key="calculator-mode").set_value("Recorded practice session").run()
        assert not list(rendered.exception)
        calculator_metrics = {item.label: str(item.value) for item in rendered.metric}
        assert calculator_metrics["Cases attempted"] == "4"
        assert calculator_metrics["Model execution attempts"] == "0"
        assert calculator_metrics["Failed model attempts"] == "0"


def test_streamlit_demonstration_routes_purchase_order_status_into_ordinary_source_panel():
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    with TemporaryDirectory() as workbench, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "1", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
        rendered.radio(key="workspace-mode").set_value("Demonstration").run()
        rendered.button(key="timer-demonstration-practice-001-begin").click().run()
        assert not list(rendered.exception)
        source_text = " ".join(item.value for item in rendered.markdown)
        assert "Purchase order: Not provided" in source_text
        assert "Purchase-order requirement: Not required under the controlled $1,000.00 threshold." in source_text
        assert "Technical source details" in [item.label for item in rendered.expander]
