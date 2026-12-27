"""Evidence-linked sensitivity integration and state-boundary regressions."""

from __future__ import annotations

import os
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import app
from synthetic_work_economics.experiments.invoice_processing import (
    ManualWorkflow,
    evaluate_invoice,
    load_practice_invoices,
    load_practice_references,
    output_from_evaluation,
    reconstruct_session_economics,
)
from synthetic_work_economics.economics.workbench import render_recorded_sensitivity, render_sensitivity_heatmap


class _Context:
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def metric(self, *args, **kwargs): return None


class _SensitivityUI:
    def __init__(self, *, selected=None, clicked=(), state=None):
        self.session_state = state if state is not None else {}
        self.selected = selected or {}
        self.clicked = set(clicked)
        self.infos = []
        self.captions = []
        self.tables = []
        self.charts = []
        self.rerun_count = 0
    def expander(self, *args, **kwargs): return _Context()
    def caption(self, value, **kwargs): self.captions.append(value)
    def info(self, value, **kwargs): self.infos.append(value)
    def dataframe(self, value, **kwargs): self.tables.append(value)
    def selectbox(self, label, options, *, key, **kwargs):
        value = self.selected.get(key, options[0])
        self.session_state[key] = value
        return value
    def select_slider(self, label, *, options, value, key, **kwargs):
        chosen = self.session_state.get(key, value)
        if chosen not in options: chosen = value
        self.session_state[key] = chosen
        return chosen
    def button(self, label, *, key, **kwargs): return key in self.clicked
    def columns(self, count): return [_Context() for _ in range(count)]
    def altair_chart(self, chart, **kwargs): self.charts.append(chart)
    def rerun(self): self.rerun_count += 1


def _snapshot(*, total=Decimal("12"), complete=True, accepted=2, correct_accepted=1, correct_dispositioned=2, attempted=2, dispositions=2):
    return {
        "cost_complete": complete, "cases_attempted": attempted,
        "completed_dispositions": dispositions, "accepted_count": accepted,
        "correctly_accepted_count": correct_accepted,
        "correctly_dispositioned_count": correct_dispositioned,
        "active_human_effort_ms": Decimal("120000"), "known_labor_cost": Decimal("2"),
        "known_inference_cost": Decimal("10"), "total_workflow_cost": total if complete else None,
        "cost_per_accepted": total / accepted if complete and accepted else None,
        "cost_per_correctly_accepted": total / correct_accepted if complete and correct_accepted else None,
        "cost_per_correctly_dispositioned": total / correct_dispositioned if complete and correct_dispositioned else None,
        "measurement_completeness": {"labor_cost": complete, "inference_cost": complete},
    }


def _completed_manual_session():
    from tests.test_workbench_app import FakeStreamlit

    fake = FakeStreamlit(session_state={
        "practice_session_nonce": "sensitivity-test",
        "research_settings": {"hourly_labor_rate": "60", "inference_cost_basis": "unknown"},
    })
    with patch.object(app, "_public_mode", return_value=True):
        for index, invoice in enumerate(load_practice_invoices().values()):
            output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
            run = ManualWorkflow().process(
                invoice, output=output, timestamp_utc=f"2026-12-01T12:0{index}:00Z",
                human_effort_ms=Decimal("120000"),
            )
            app._record_run(fake, invoice, run, "practice")
        session = fake.session_state["workflow_sessions"]["practice:sensitivity-test:manual"]
        for invoice in load_practice_invoices().values():
            session.checkpoint_review_interval(
                f"timer-practice-sensitivity-test-manual-{invoice.case_id}", invoice.case_id,
                "completed", "120000", "2026-12-01T12:10:00Z", "120000",
            )
    return session


def test_results_app_routes_session_reconstruction_into_evidence_sensitivity():
    session = _completed_manual_session()
    original = session.completed["practice-001"].output.copy()
    snapshot = reconstruct_session_economics(session, load_practice_references(), load_practice_invoices())
    assert snapshot["correctly_dispositioned_count"] > snapshot["correctly_accepted_count"]
    with TemporaryDirectory() as directory, patch.dict(os.environ, {
        "SWE_PUBLIC_MODE": "1", "SWE_WORKBENCH_DIR": directory,
        "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1",
    }):
        rendered = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        rendered.session_state["workflow_sessions"] = {"practice:sensitivity-test:manual": session}
        rendered.radio(key="workspace-mode").set_value("Results").run()
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        assert any(item.label == "Economic Sensitivity Analysis" for item in rendered.get("expander"))
        measure = rendered.selectbox(key="sensitivity-results-" + session.session_id + "-outcome-measure")
        assert measure.value == "Approved invoices"
        assert any(item.label == "Cost per approved invoice" for item in rendered.metric)
        measure.set_value("Correctly dispositioned outcomes").run()
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        assert any(item.label == "Cost per correctly dispositioned outcome" for item in rendered.metric)
        assert any(item.label == "Modeled correctly dispositioned outcomes" and str(item.value) == str(snapshot["correctly_dispositioned_count"]) for item in rendered.metric)
        rendered.button(key=f"sensitivity-results-{session.session_id}-continue").click().run()
        assert rendered.radio(key="workspace-mode").value == "Economics Calculator"
        assert rendered.radio(key="calculator-mode").value == "Recorded practice session"
        assert rendered.number_input(key="sensitivity-generated").value == snapshot["completed_dispositions"]
        assert rendered.number_input(key="sensitivity-fixed-cost").value == float(snapshot["total_workflow_cost"])
        assert any("Scenario carried from Results session" in item.value for item in rendered.info)
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        assert not list(rendered.exception), [item.value for item in rendered.exception]
    assert session.completed["practice-001"].output == original
    assert session.settings["hourly_labor_rate"] == "60"


def test_practice_route_does_not_show_sensitivity_before_a_submitted_decision():
    with TemporaryDirectory() as directory, patch.dict(os.environ, {
        "SWE_PUBLIC_MODE": "1", "SWE_WORKBENCH_DIR": directory,
        "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1",
    }):
        rendered = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        rendered.radio(key="workspace-mode").set_value("Practice").run()
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        assert not any(item.label == "Economic Sensitivity Analysis" for item in rendered.get("expander"))
        assert not list(rendered.exception), [item.value for item in rendered.exception]


def test_completed_practice_case_shows_read_only_sensitivity_after_submission():
    session = _completed_manual_session()
    with TemporaryDirectory() as directory, patch.dict(os.environ, {
        "SWE_PUBLIC_MODE": "1", "SWE_WORKBENCH_DIR": directory,
        "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1",
    }):
        rendered = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        rendered.session_state["practice_session_nonce"] = "sensitivity-test"
        rendered.session_state["workflow_sessions"] = {"practice:sensitivity-test:manual": session}
        rendered.radio(key="workspace-mode").set_value("Practice").run()
        assert not list(rendered.exception), [item.value for item in rendered.exception]
        assert any(item.label == "Economic Sensitivity Analysis" for item in rendered.get("expander"))
        assert "active_timer_key" not in rendered.session_state or rendered.session_state["active_timer_key"] is None
        assert not list(rendered.exception), [item.value for item in rendered.exception]


def test_recorded_baseline_denominators_and_scenario_changes_do_not_mutate_source():
    snapshot = _snapshot(accepted=1, correct_accepted=1, correct_dispositioned=2)
    source = dict(snapshot)
    state = {}
    ui = _SensitivityUI(selected={"sensitivity-results-session-x-outcome-measure": "Correctly dispositioned outcomes"}, state=state)
    result = render_recorded_sensitivity(ui, snapshot, session_id="session-x", workspace="results")
    assert result["denominator"] == 2
    assert result["outcome_count"] == 2  # correct escalation is included
    assert result["baseline"].accepted_outcomes == 2
    assert result["baseline"].total_cost == Decimal("12")
    assert snapshot == source
    assert len(ui.charts) == 1


def test_unknown_partial_zero_cost_and_zero_outcome_are_distinct():
    unknown = _snapshot(total=None, complete=False)
    unknown_ui = _SensitivityUI()
    assert render_recorded_sensitivity(unknown_ui, unknown, session_id="unknown", workspace="results") is None
    assert not unknown_ui.charts
    assert any("incomplete" in item.lower() or "unavailable" in item.lower() for item in unknown_ui.infos + unknown_ui.captions)

    partial = _snapshot(total=None, complete=False, attempted=3, dispositions=2)
    partial_ui = _SensitivityUI()
    render_recorded_sensitivity(partial_ui, partial, session_id="partial", workspace="practice")
    assert any("partial-session" in item for item in partial_ui.infos)
    assert not partial_ui.charts

    zero_cost = _snapshot(total=Decimal("0"), complete=True)
    zero_cost_ui = _SensitivityUI()
    zero_cost_result = render_recorded_sensitivity(zero_cost_ui, zero_cost, session_id="zero-cost", workspace="results")
    assert zero_cost_result["baseline"].total_cost == Decimal("0")
    assert zero_cost_ui.charts

    no_success = _snapshot(total=Decimal("4"), complete=True, accepted=0, correct_accepted=0, correct_dispositioned=0)
    no_success_ui = _SensitivityUI(selected={"sensitivity-results-no-success-outcome-measure": "Correctly approved invoices"})
    no_success_result = render_recorded_sensitivity(no_success_ui, no_success, session_id="no-success", workspace="results")
    assert no_success_result["baseline"].accepted_outcomes == 0
    assert no_success_result["baseline"].cost_per_accepted_outcome is None


def test_workspace_session_keys_reset_and_continue_carry_only_scenario_values():
    snapshot = _snapshot()
    state = {}
    ui = _SensitivityUI(state=state)
    render_recorded_sensitivity(ui, snapshot, session_id="one", workspace="results")
    render_recorded_sensitivity(ui, snapshot, session_id="two", workspace="results")
    render_recorded_sensitivity(ui, snapshot, session_id="one", workspace="practice")
    assert "sensitivity-results-one-selected-rate" in state
    assert "sensitivity-results-two-selected-rate" in state
    assert "sensitivity-practice-one-selected-rate" in state
    assert state["sensitivity-results-one-selected-rate"] == "100%"

    action_key = "sensitivity-results-one-continue"
    action_ui = _SensitivityUI(clicked={action_key}, state=state)
    render_recorded_sensitivity(action_ui, snapshot, session_id="one", workspace="results")
    carried = state["calculator-sensitivity-prefill"]
    assert carried["generated_outputs"] == 2
    assert carried["fixed_expenditure"] == Decimal("12")
    assert carried["baseline_rate"] == Decimal("1")
    assert state["workspace-mode-request"] == "Economics Calculator"
    assert state["calculator-mode-request"] == "Recorded practice session"
    assert action_ui.rerun_count == 1


def test_reset_returns_controls_to_recorded_baseline_and_delete_clears_session_state():
    snapshot = _snapshot()
    state = {}
    ui = _SensitivityUI(state=state)
    render_recorded_sensitivity(ui, snapshot, session_id="one", workspace="results")
    state["sensitivity-results-one-selected-rate"] = "20%"
    state["sensitivity-results-one-selected-review"] = "$40"
    reset_ui = _SensitivityUI(clicked={"sensitivity-results-one-reset"}, state=state)
    reset_result = render_recorded_sensitivity(reset_ui, snapshot, session_id="one", workspace="results")
    assert reset_result["selected"].acceptance_rate == Decimal("1")
    assert reset_result["selected"].human_review_expenditure == Decimal("0")
    assert state["sensitivity-results-one-selected-rate"] == "100%"

    from synthetic_work_economics.experiments.invoice_processing import new_session
    session = new_session("practice", ["practice-001"], workflow_id="manual")
    state.update({
        "workflow_sessions": {"practice:clean:manual": session},
        "sensitivity-results-" + session.session_id + "-selected-rate": "40%",
        "sensitivity-practice-" + session.session_id + "-selected-review": "$20",
        "research_settings": {"frozen-config-sentinel": "unchanged"},
    })
    app._clear_deleted_session_ui_state(_SensitivityUI(state=state), session.session_id)
    assert not any(str(key).startswith((f"sensitivity-results-{session.session_id}-", f"sensitivity-practice-{session.session_id}-")) for key in state)
    assert state["research_settings"] == {"frozen-config-sentinel": "unchanged"}


def test_sensitivity_heatmap_keeps_small_nonzero_per_outcome_cost_visible():
    ui = _SensitivityUI()
    render_sensitivity_heatmap(
        ui, key_prefix="format-test", generated_outputs=10,
        fixed_expenditure=Decimal("0.0004"), baseline_rate=Decimal("1"),
        baseline_review_expenditure=Decimal("0"),
    )
    specification = ui.charts[0].to_dict()
    values = specification["data"]["values"]
    assert any(item["cell"] == "$0.00004" for item in values)
    assert all(item["cell"] != "$0.0000" for item in values)
    baseline = next(item for item in values if item["baseline"])
    assert baseline["cell_label"] == "★ $0.00004"
    assert baseline["baseline_label"] == "Baseline scenario"
    assert specification["layer"][1]["mark"]["stroke"] == "#111827"
    assert specification["layer"][1]["mark"]["fontWeight"] == "bold"
    assert "amber outline" in ui.captions[-3]
    accessible_rows = next(rows for rows in ui.tables if rows and "Scenario role" in rows[0])
    assert any(row["Scenario role"] == "Baseline scenario" and row["Cost per outcome"] == "$0.00004" for row in accessible_rows)
