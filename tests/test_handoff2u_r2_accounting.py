"""Recorded-session accounting regressions for Handoff 2U-R2."""

from __future__ import annotations

import json
from decimal import Decimal

from synthetic_work_economics.economics.calculator import hypothetical_export
from synthetic_work_economics.economics.outcomes import cost_per_count
from synthetic_work_economics.economics.costs import calculate_labor_cost
from synthetic_work_economics.experiments.invoice_processing import (
    Decision,
    DecisionRecord,
    EventLog,
    ManualWorkflow,
    contract_to_dict,
    evaluate_invoice,
    load_practice_invoices,
    load_practice_references,
    new_session,
    output_from_evaluation,
    reconstruct_session_economics,
    reconstruct_session_results,
    workflow_cost,
)
from synthetic_work_economics.experiments.invoice_processing.contracts import WorkflowOutput


STAMP = "2026-12-26T12:00:00Z"


def _manual_session(efforts: list[Decimal], *, rate: str | None = "60"):
    invoices = load_practice_invoices()
    references = load_practice_references()
    selected = list(invoices.values())[: len(efforts)]
    session = new_session("practice", [invoice.case_id for invoice in selected], workflow_id="manual")
    if rate is not None:
        session.settings["hourly_labor_rate"] = rate
    for index, (invoice, effort) in enumerate(zip(selected, efforts)):
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc=STAMP, human_effort_ms=effort)
        session.record_decision(DecisionRecord(
            invoice.case_id, "manual", run.output.decision.value, STAMP,
            {"reviewed_output": contract_to_dict(run.output), "events": [contract_to_dict(event) for event in run.events]},
        ))
        session.checkpoint_review_interval(f"manual-{index}", invoice.case_id, "completed", str(effort), STAMP, "1000")
    return session, references, {invoice.case_id: invoice for invoice in selected}


def _agent_case(session, invoice, *, effort=Decimal("1000"), inference=Decimal("0.01"), terminal_failure=False, index=0):
    if terminal_failure:
        output = WorkflowOutput(invoice.case_id, "agent-assisted", {}, (), (), Decision.ESCALATE, None, (), {}, "failed", "timeout")
        status = "technical_failure"
        decision = "Escalate"
        execution_type = "model_execution_failed"
    else:
        output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        status = "completed"
        decision = output.decision.value
        execution_type = "model_execution_completed"
    events = [
        EventLog(invoice.case_id, "agent-assisted", execution_type, STAMP,
                 processing_duration_ms="10", model_execution_duration_ms="10",
                 input_tokens=10, output_tokens=10, inference_cost=inference),
        EventLog(invoice.case_id, "agent-assisted", "failure_handled" if terminal_failure else "human_verification", STAMP,
                 processing_duration_ms="1000", active_human_effort_ms=effort,
                 verification_events=0 if terminal_failure else 1),
    ]
    payload = {"terminal_status": status, "reviewed_output": contract_to_dict(output), "events": [contract_to_dict(event) for event in events]}
    session.record_decision(DecisionRecord(invoice.case_id, "agent-assisted", decision, STAMP, payload))
    session.checkpoint_review_interval(f"agent-{index}", invoice.case_id, "completed", str(effort), STAMP, "1000")


def _agent_session(*, failure_cost=Decimal("0.01"), include_success=True, include_failure=True, unfinished=False):
    invoices = load_practice_invoices()
    references = load_practice_references()
    ids = ["practice-001", "practice-003"]
    if unfinished:
        ids.append("practice-004")
    selected = {case_id: invoices[case_id] for case_id in ids}
    session = new_session("practice", ids, workflow_id="agent-assisted")
    session.settings.update(hourly_labor_rate="60", inference_cost_basis="unknown")
    if include_success:
        _agent_case(session, selected["practice-001"], index=0)
    if include_failure:
        _agent_case(session, selected["practice-003"], inference=failure_cost, terminal_failure=True, index=1)
    return session, references, selected


def test_labor_uses_shared_hourly_conversion_and_export_matches_results():
    session, references, invoices = _manual_session([Decimal("3497.52"), Decimal("0"), Decimal("0"), Decimal("0")])
    snapshot = reconstruct_session_economics(session, references, invoices)
    expected = calculate_labor_cost(Decimal("3497.52") / Decimal("60000"), Decimal("60"))
    assert expected == Decimal("0.058292")
    assert snapshot["known_labor_cost"] == expected
    assert snapshot["total_workflow_cost"] == expected
    assert snapshot["cost_per_correctly_dispositioned"] == Decimal("0.014573")

    results = reconstruct_session_results(session, references, invoices)
    results_labor = sum((calculate_labor_cost(item.measurement.active_human_effort_ms / Decimal("60000"), Decimal("60")) for item in results), Decimal("0"))
    assert results_labor == snapshot["known_labor_cost"]
    assert sum((workflow_cost(item.measurement, Decimal("60")) for item in results), Decimal("0")) == snapshot["total_workflow_cost"]

    # This follows the evidence-derived Calculator export path and inspects
    # the serialized JSON value, rather than only a rendered metric.
    exported = hypothetical_export(
        mode="evidence-derived", scenario_id=f"session-{session.session_id}",
        source_session_id=session.session_id, assumptions={"hourly_rate": Decimal("60")},
        outputs={"known_labor_cost": snapshot["known_labor_cost"], "alternative_total_cost": snapshot["total_workflow_cost"]},
    )
    decoded = json.loads(json.dumps(exported, default=str))
    assert Decimal(decoded["modeled_outputs"]["known_labor_cost"]) == expected
    assert Decimal(decoded["modeled_outputs"]["alternative_total_cost"]) == expected


def test_labor_zero_missing_rate_and_partial_effort_keep_distinct_semantics():
    zero_session, refs, invoices = _manual_session([Decimal("60000"), Decimal("0"), Decimal("0"), Decimal("0")], rate="0")
    zero = reconstruct_session_economics(zero_session, refs, invoices)
    assert zero["known_labor_cost"] == Decimal("0")
    assert zero["total_workflow_cost"] == Decimal("0")

    no_rate, refs, invoices = _manual_session([Decimal("60000"), Decimal("0"), Decimal("0"), Decimal("0")], rate=None)
    missing = reconstruct_session_economics(no_rate, refs, invoices)
    assert missing["known_labor_cost"] is None
    assert missing["total_workflow_cost"] is None

    partial, refs, invoices = _manual_session([Decimal("30000"), Decimal("0"), Decimal("0"), Decimal("0")])
    first = partial.case_ids[0]
    partial.review_intervals[first][0]["effort_completeness"] = "partial"
    partial_snapshot = reconstruct_session_economics(partial, refs, invoices)
    assert partial_snapshot["known_labor_cost"] == Decimal("0.5")
    assert partial_snapshot["known_cost_subtotal"] == Decimal("0.5")
    assert partial_snapshot["total_workflow_cost"] is None


def test_complete_terminal_failure_cost_is_included_without_outcome_credit():
    session, references, invoices = _agent_session()
    snapshot = reconstruct_session_economics(session, references, invoices)
    each_case = calculate_labor_cost(Decimal("1000") / Decimal("60000"), Decimal("60")) + Decimal("0.01")
    assert each_case == Decimal("0.02666666666666666666666666667")
    assert snapshot["attempt_count"] == 2
    assert snapshot["completed_dispositions"] == 1
    assert snapshot["correctly_dispositioned_count"] == 1
    expected_labor = calculate_labor_cost(Decimal("1000") / Decimal("60000"), Decimal("60")) * 2
    assert snapshot["known_labor_cost"] == expected_labor
    assert snapshot["known_inference_cost"] == Decimal("0.02")
    assert snapshot["known_cost_subtotal"] == Decimal("0.05333333333333333333333333334")
    assert snapshot["total_workflow_cost"] == snapshot["known_cost_subtotal"]
    assert snapshot["cost_per_correctly_dispositioned"] == snapshot["total_workflow_cost"]
    results = reconstruct_session_results(session, references, invoices)
    results_total = sum((workflow_cost(case.measurement, Decimal("60")) for case in results), Decimal("0"))
    assert results_total == snapshot["total_workflow_cost"]
    assert cost_per_count(results_total, 1, "correct disposition")[0] == snapshot["cost_per_correctly_dispositioned"]
    failed = next(case for case in snapshot["cases"] if case.case_state == "terminal_technical_failure")
    assert failed.score is None
    assert failed.measurement.inference_cost == Decimal("0.01")
    assert failed.measurement.inference_cost_complete


def test_unknown_failed_cost_withholds_total_but_retains_known_subtotal():
    session, references, invoices = _agent_session(failure_cost=None)
    snapshot = reconstruct_session_economics(session, references, invoices)
    assert snapshot["known_inference_cost"] == Decimal("0.01")
    assert snapshot["known_cost_subtotal"] == Decimal("0.01") + calculate_labor_cost(Decimal("1000") / Decimal("60000"), Decimal("60")) * 2
    assert snapshot["total_workflow_cost"] is None
    assert not snapshot["cost_complete"]


def test_unfinished_case_withholds_full_cost_even_when_terminal_costs_are_known():
    session, references, invoices = _agent_session(unfinished=True)
    snapshot = reconstruct_session_economics(session, references, invoices)
    assert snapshot["attempt_count"] == 2
    assert snapshot["total_workflow_cost"] is None
    assert not snapshot["cost_complete"]


def test_zero_correct_dispositions_has_known_total_but_undefined_success_ratio():
    invoices = load_practice_invoices()
    selected = {"practice-001": invoices["practice-001"], "practice-003": invoices["practice-003"]}
    session = new_session("practice", list(selected), workflow_id="agent-assisted")
    session.settings.update(hourly_labor_rate="60", inference_cost_basis="unknown")
    for index, invoice in enumerate(selected.values()):
        _agent_case(session, invoice, terminal_failure=True, index=index)
    snapshot = reconstruct_session_economics(session, load_practice_references(), selected)
    assert snapshot["total_workflow_cost"] is not None
    assert snapshot["correctly_dispositioned_count"] == 0
    assert snapshot["cost_per_correctly_dispositioned"] is None


def test_manual_and_agent_sessions_share_labor_arithmetic():
    manual, refs, invoices = _manual_session([Decimal("60000"), Decimal("0"), Decimal("0"), Decimal("0")])
    manual_snapshot = reconstruct_session_economics(manual, refs, invoices)
    agent, refs, agent_invoices = _agent_session()
    agent_snapshot = reconstruct_session_economics(agent, refs, agent_invoices)
    assert manual_snapshot["known_labor_cost"] == Decimal("1")
    assert agent_snapshot["known_labor_cost"] == calculate_labor_cost(Decimal("1000") / Decimal("60000"), Decimal("60")) * 2
    assert agent_snapshot["known_inference_cost"] == Decimal("0.02")
