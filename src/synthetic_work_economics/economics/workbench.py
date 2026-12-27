"""Streamlit view for interactive, evidence-separated economic scenarios."""

from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Iterable

from .calculator import article_scenario, hypothetical_export
from .compare import compare_workflows
from .costs import calculate_duration_cost, calculate_labor_cost
from .outcomes import cost_per_count
from .formatting import format_currency
from .sensitivity import (
    acceptance_review_sensitivity, sweep_accepted_counts, sweep_exception_rate,
    sweep_review_minutes, two_way_acceptance_review_sensitivity,
)
from ..experiments.invoice_processing.economics import reconstruct_session_economics
from ..models import ModelCostProfile, ModelIdentity, OutcomeRecord, WorkflowScenario


def render_economics_calculator(st, sessions: Iterable[Any], references, invoices, *, session_label: Callable, duration_label: Callable, money_label: Callable) -> None:
    prefill = st.session_state.pop("calculator-sensitivity-prefill", None)
    if isinstance(prefill, dict):
        st.session_state["sensitivity-generated"] = prefill["generated_outputs"]
        st.session_state["sensitivity-fixed-cost"] = float(prefill["fixed_expenditure"])
        st.session_state["sensitivity-baseline-rate"] = int((prefill["baseline_rate"] * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        st.session_state["sensitivity-baseline-review"] = float(prefill["review_expenditure"])
        st.session_state["sensitivity-selected-rate"] = f"{prefill['baseline_rate'] * Decimal('100'):.0f}%"
        st.session_state["sensitivity-selected-review"] = f"${prefill['review_expenditure']:.0f}"
        st.session_state["sensitivity-recorded-context"] = prefill["source_label"]
        st.session_state["calculator-source-session-id"] = prefill["source_session_id"]
        st.session_state["calculator-sensitivity-source-session-id"] = prefill["source_session_id"]
        st.session_state.pop("calculator-session-select", None)
    st.subheader("Economics Calculator")
    st.caption("Explore how time, compute, and human attention contribute to dependable work. Scenarios are analysis only and never change practice records.")
    nav = st.columns(2)
    if nav[0].button("Continue to invoice demonstration", key="calculator-continue-demo"):
        st.session_state["workspace-mode-request"] = "Demonstration"
        st.rerun()
    if nav[1].button("View session economics", key="calculator-open-recorded"):
        st.session_state["calculator-mode-request"] = "Recorded practice session"
        st.rerun()
    requested_mode = st.session_state.pop("calculator-mode-request", None)
    if requested_mode:
        st.session_state["calculator-mode"] = requested_mode
    mode = st.radio("Explore", ["Published example", "Hypothetical workflows", "Recorded practice session"], horizontal=True, key="calculator-mode")
    if mode == "Published example":
        _published(st)
    elif mode == "Hypothetical workflows":
        _hypothetical(st)
    else:
        _recorded(st, list(sessions), references, invoices, session_label, duration_label, money_label)
    _two_way_sensitivity(st, published_example=mode == "Published example", recorded_session=mode == "Recorded practice session")


def render_sensitivity_heatmap(
    st, *, key_prefix: str, generated_outputs: int, fixed_expenditure: Decimal,
    baseline_rate: Decimal, baseline_review_expenditure: Decimal,
    rate_axis_label: str = "Acceptance rate",
    review_axis_label: str = "Total human review expenditure (USD)",
    selected_review_label: str = "Human review expenditure",
    baseline_review_label: str = "Baseline review expenditure",
    outcome_label: str = "Accepted outcomes",
    baseline_outcome_label: str = "Baseline accepted outcomes",
    selected_cost_label: str = "Cost per accepted outcome",
    baseline_cost_label: str = "Baseline cost / accepted",
    reset_to_baseline: bool = False,
) -> dict[str, Any]:
    """Shared heatmap and scenario presentation for calculator and evidence views."""
    selected_rate_key = f"{key_prefix}-selected-rate"
    selected_review_key = f"{key_prefix}-selected-review"
    if reset_to_baseline and st.button("Reset to recorded baseline", key=f"{key_prefix}-reset"):
        st.session_state.pop(selected_rate_key, None)
        st.session_state.pop(selected_review_key, None)

    acceptance_rates = tuple(sorted({*(Decimal(value) / Decimal("100") for value in (20, 40, 60, 80, 100)), baseline_rate}))
    review_levels = tuple(sorted({*(Decimal(value) for value in (0, 20, 40, 60, 80)), baseline_review_expenditure}))
    matrix = two_way_acceptance_review_sensitivity(
        generated_outputs=generated_outputs, fixed_non_review_expenditure=fixed_expenditure,
        acceptance_rates=acceptance_rates, human_review_expenditures=review_levels,
    )
    def format_rate(value: Decimal) -> str:
        percent = value * Decimal("100")
        return f"{percent:.0f}%" if percent == percent.to_integral_value() else f"{percent:.2f}%"
    rate_labels = [format_rate(value) for value in acceptance_rates]
    format_review = lambda value: format_currency(value, precision=2)
    review_labels = [format_review(value) for value in review_levels]
    baseline_rate_label = format_rate(baseline_rate)
    selected_rate_default = st.session_state.get(selected_rate_key, baseline_rate_label)
    if selected_rate_default not in rate_labels:
        selected_rate_default = baseline_rate_label
    selected_review_default = st.session_state.get(selected_review_key, format_review(baseline_review_expenditure))
    if selected_review_default not in review_labels:
        selected_review_default = format_review(baseline_review_expenditure)
    chosen_rate_label = st.select_slider("Heatmap outcome rate", options=rate_labels, value=selected_rate_default, key=selected_rate_key)
    chosen_review_label = st.select_slider(f"Heatmap {selected_review_label.lower()}", options=review_labels, value=selected_review_default, key=selected_review_key)
    baseline = acceptance_review_sensitivity(
        generated_outputs=generated_outputs, fixed_non_review_expenditure=fixed_expenditure,
        acceptance_rate=baseline_rate, human_review_expenditure=baseline_review_expenditure,
    )
    heatmap_data = []
    for row in matrix:
        for point in row:
            heatmap_data.append({
                "acceptance": format_rate(point.acceptance_rate),
                "review": format_review(point.human_review_expenditure),
                "cost": float(point.cost_per_accepted_outcome) if point.cost_per_accepted_outcome is not None else None,
                "cell": format_currency(point.cost_per_accepted_outcome, precision=4),
                "cell_label": ("★ " if point.acceptance_rate == baseline.acceptance_rate and point.human_review_expenditure == baseline.human_review_expenditure else "") + format_currency(point.cost_per_accepted_outcome, precision=4),
                "baseline_label": "Baseline scenario" if point.acceptance_rate == baseline.acceptance_rate and point.human_review_expenditure == baseline.human_review_expenditure else "Modeled scenario",
                "outcomes": point.accepted_outcomes,
                "baseline": point.acceptance_rate == baseline.acceptance_rate and point.human_review_expenditure == baseline.human_review_expenditure,
            })
    import altair as alt
    chart_data = alt.Data(values=heatmap_data)
    cells = alt.Chart(chart_data).mark_rect().encode(
        x=alt.X("acceptance:O", sort=rate_labels, title=rate_axis_label),
        y=alt.Y("review:O", sort=review_labels, title=review_axis_label),
        color=alt.Color("cost:Q", title="USD per outcome", scale=alt.Scale(scheme="viridis")),
        stroke=alt.condition("datum.baseline", alt.value("#f59e0b"), alt.value("#ffffff")),
        strokeWidth=alt.condition("datum.baseline", alt.value(4), alt.value(1)),
        tooltip=[alt.Tooltip("acceptance:N", title=rate_axis_label), alt.Tooltip("review:N", title=selected_review_label), alt.Tooltip("cell:N", title="USD per outcome"), alt.Tooltip("outcomes:Q", title=outcome_label), alt.Tooltip("baseline_label:N", title="Scenario role")],
    )
    labels = alt.Chart(chart_data).mark_text(fontSize=13, fontWeight="bold", color="white", stroke="#111827", strokeWidth=1.25).encode(
        x=alt.X("acceptance:O", sort=rate_labels), y=alt.Y("review:O", sort=review_labels), text="cell_label:N",
    )
    st.altair_chart((cells + labels).properties(height=300), width="stretch")
    st.caption("Numeric labels use a dark outline for contrast across the color scale. Darker cells indicate lower unit cost; brighter cells indicate higher cost. The ★ marker and amber outline identify the baseline. Select a row and column to inspect a scenario.")
    with st.expander("Heatmap values and baseline marker", expanded=False):
        st.dataframe(
            [{"Outcome rate": item["acceptance"], "Review expenditure": item["review"], "Cost per outcome": item["cell"], "Modeled outcomes": item["outcomes"], "Scenario role": item["baseline_label"]} for item in heatmap_data],
            hide_index=True, width="stretch",
        )
    rate_index = rate_labels.index(chosen_rate_label)
    review_index = review_labels.index(chosen_review_label)
    selected = matrix[review_index][rate_index]
    selected_summary = st.columns(5)
    selected_summary[0].metric(rate_axis_label, chosen_rate_label)
    selected_summary[1].metric(selected_review_label, chosen_review_label)
    selected_summary[2].metric(outcome_label, selected.accepted_outcomes)
    selected_summary[3].metric("Total processing expenditure", format_currency(selected.total_cost))
    selected_summary[4].metric(selected_cost_label, format_currency(selected.cost_per_accepted_outcome, precision=4) if selected.cost_per_accepted_outcome is not None else "Unavailable: zero outcomes")
    baseline_summary = st.columns(5)
    baseline_summary[0].metric("Baseline outcome rate", baseline_rate_label)
    baseline_summary[1].metric(baseline_review_label, format_review(baseline_review_expenditure))
    baseline_summary[2].metric(baseline_outcome_label, baseline.accepted_outcomes)
    baseline_summary[3].metric("Baseline total expenditure", format_currency(baseline.total_cost))
    baseline_summary[4].metric(baseline_cost_label, format_currency(baseline.cost_per_accepted_outcome, precision=4) if baseline.cost_per_accepted_outcome is not None else "Unavailable: zero outcomes")
    st.caption("All expenditure and unit-cost values are USD.")
    st.caption("Accepted outcome counts use nearest-integer rounding with exact halves rounded upward. A zero count makes unit cost unavailable, never zero or infinity.")
    return {"matrix": matrix, "baseline": baseline, "selected": selected, "acceptance_rates": acceptance_rates, "review_levels": review_levels}


def render_recorded_sensitivity(st, snapshot: dict[str, Any], *, session_id: str, workspace: str, session_settings: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Present authoritative session reconstruction plus a separate what-if grid."""
    complete = bool(snapshot.get("cost_complete"))
    with st.expander("Economic Sensitivity Analysis", expanded=False):
        st.caption("Sensitivity analysis explores alternative economic assumptions. These scenarios do not modify the original workflow evidence or establish observed performance under the hypothetical conditions.")
        st.caption("Practice measurements and Results reference scores are read-only inputs here. Correct escalations count as correct dispositions; approval rates are not correctness rates.")
        if workspace == "practice" and snapshot.get("completed_dispositions", 0) < snapshot.get("cases_attempted", 0):
            st.info("Provisional partial-session analysis: some attempted cases are unfinished or have no completed disposition.")
        elif not complete:
            st.info("The recorded session is incomplete or its required cost measurements are unavailable. The recorded baseline is preserved; no complete-cost heatmap is inferred.")

        def money(value: Any, *, status: str = "complete") -> str:
            if value is None:
                return "Unknown / incomplete"
            return format_currency(value, include_currency_code=True) + ("" if status == "complete" else " known; partial")

        def outcome_money(value: Any, count: Any) -> str:
            if value is not None:
                return format_currency(value, precision=4)
            return "Undefined: zero outcomes" if count == 0 else "Unknown / incomplete"

        labor_status = "complete" if snapshot.get("measurement_completeness", {}).get("labor_cost") else "partial"
        inference_status = "complete" if snapshot.get("measurement_completeness", {}).get("inference_cost") else "partial"
        assumptions = session_settings or {}
        basis_labels = {"unknown": "Unknown", "illustrative_token_pricing": "Illustrative token pricing", "local_compute_allocation": "Local compute allocation"}
        baseline_rows = [
            {"Recorded measure": "Cases attempted", "Value": str(snapshot.get("cases_attempted", "Unknown")), "Source": "Recorded case state"},
            {"Recorded measure": "Completed dispositions", "Value": str(snapshot.get("completed_dispositions", "Unknown")), "Source": "Recorded decisions"},
            {"Recorded measure": "Approved invoices", "Value": str(snapshot.get("accepted_count", "Unknown")), "Source": "Recorded dispositions"},
            {"Recorded measure": "Correctly approved invoices", "Value": str(snapshot.get("correctly_accepted_count", "Unknown")), "Source": "Reference scoring after submission"},
            {"Recorded measure": "Correctly dispositioned invoices", "Value": str(snapshot.get("correctly_dispositioned_count", "Unknown")), "Source": "Reference scoring; includes correct escalations"},
            {"Recorded measure": "Recorded active human effort (ms)", "Value": str(snapshot.get("active_human_effort_ms", "Unknown")), "Source": "Recorded event measurements"},
            {"Recorded measure": "Human labor cost", "Value": money(snapshot.get("known_labor_cost"), status=labor_status), "Source": "Recorded effort and saved hourly rate"},
            {"Recorded measure": "Saved labor rate", "Value": f"${assumptions['hourly_labor_rate']}/hour" if assumptions.get("hourly_labor_rate") is not None else "Unknown / not configured", "Source": "Session economic assumptions"},
            {"Recorded measure": "Inference cost", "Value": money(snapshot.get("known_inference_cost"), status=inference_status), "Source": "Recorded attempts and saved costing basis"},
            {"Recorded measure": "Saved inference costing basis", "Value": basis_labels.get(assumptions.get("inference_cost_basis"), "Unknown / legacy basis unavailable"), "Source": "Session economic assumptions"},
            {"Recorded measure": "Total workflow cost", "Value": money(snapshot.get("total_workflow_cost")), "Source": "Authoritative session economics reconstruction"},
            {"Recorded measure": "Cost per approved invoice", "Value": outcome_money(snapshot.get("cost_per_accepted"), snapshot.get("accepted_count")), "Source": "Authoritative session economics reconstruction"},
            {"Recorded measure": "Cost per correctly approved invoice", "Value": outcome_money(snapshot.get("cost_per_correctly_accepted"), snapshot.get("correctly_accepted_count")), "Source": "Authoritative session economics reconstruction"},
            {"Recorded measure": "Cost per correctly dispositioned invoice", "Value": outcome_money(snapshot.get("cost_per_correctly_dispositioned"), snapshot.get("correctly_dispositioned_count")), "Source": "Authoritative session economics reconstruction"},
        ]
        st.dataframe(baseline_rows, hide_index=True, width="stretch")
        if not complete:
            st.caption("Known subtotals remain visible above. Missing or partial labor/inference evidence is not treated as zero.")
            _continue_to_calculator(st, None, key=f"sensitivity-{workspace}-{session_id}-continue")
            return None
        denominator = int(snapshot.get("completed_dispositions", 0))
        if denominator <= 0:
            st.info("No completed dispositions establish an outcome-rate denominator yet. The heatmap is unavailable; continue in the Economics Calculator for a separate hypothetical scenario.")
            _continue_to_calculator(st, None, key=f"sensitivity-{workspace}-{session_id}-continue")
            return None
        outcomes = {
            "Approved invoices": (int(snapshot.get("accepted_count", 0)), "Approved invoices", "Approved-invoice rate", "Cost per approved invoice", "Baseline cost / approved"),
            "Correctly approved invoices": (int(snapshot.get("correctly_accepted_count", 0)), "Correctly approved invoices", "Correct-approval rate (modeled)", "Cost per correctly approved invoice", "Baseline cost / correct approval"),
            "Correctly dispositioned outcomes": (int(snapshot.get("correctly_dispositioned_count", 0)), "Correctly dispositioned outcomes", "Correct-disposition rate (modeled)", "Cost per correctly dispositioned outcome", "Baseline cost / correct disposition"),
        }
        choice_key = f"sensitivity-{workspace}-{session_id}-outcome-measure"
        choice = st.selectbox("Outcome denominator for sensitivity", list(outcomes), key=choice_key)
        outcome_count, outcome_label, axis_label, cost_label, baseline_cost_label = outcomes[choice]
        baseline_rate = Decimal(outcome_count) / Decimal(denominator)
        st.caption(f"Observed baseline: {outcome_count} {outcome_label.lower()} among {denominator} completed dispositions. The rate axis varies a hypothetical scenario assumption; it is not a prediction. Recorded total workflow expenditure is held as the scenario base. The vertical axis adds hypothetical review expenditure and does not reclassify recorded labor or inference costs.")
        result = render_sensitivity_heatmap(
            st, key_prefix=f"sensitivity-{workspace}-{session_id}", generated_outputs=denominator,
            fixed_expenditure=Decimal(str(snapshot["total_workflow_cost"])), baseline_rate=baseline_rate,
            baseline_review_expenditure=Decimal("0"), rate_axis_label=axis_label,
            review_axis_label="Additional modeled human review expenditure (USD)",
            selected_review_label="Additional modeled review expenditure",
            baseline_review_label="Baseline additional review assumption",
            outcome_label=f"Modeled {outcome_label.lower()}",
            baseline_outcome_label=f"Recorded baseline {outcome_label.lower()}",
            selected_cost_label=cost_label, baseline_cost_label=baseline_cost_label,
            reset_to_baseline=True,
        )
        result = {**result, "denominator": denominator, "outcome_count": outcome_count, "outcome_label": outcome_label, "session_id": session_id, "workspace": workspace, "fixed_expenditure": Decimal(str(snapshot["total_workflow_cost"]))}
        _continue_to_calculator(
            st,
            {"generated_outputs": denominator, "fixed_expenditure": result["fixed_expenditure"],
             "baseline_rate": result["selected"].acceptance_rate,
             "review_expenditure": result["selected"].human_review_expenditure,
             "source_session_id": session_id,
             "source_label": f"{workspace.title()} session {session_id}"},
            key=f"sensitivity-{workspace}-{session_id}-continue",
        )
        return result


def _continue_to_calculator(st, scenario: dict[str, Any] | None, *, key: str) -> None:
    if st.button("Continue in Economics Calculator" if scenario else "Open Economics Calculator", key=key):
        if scenario is not None:
            st.session_state["calculator-sensitivity-prefill"] = scenario
        st.session_state["calculator-mode-request"] = "Recorded practice session"
        st.session_state["workspace-mode-request"] = "Economics Calculator"
        st.rerun()


def _two_way_sensitivity(st, *, published_example: bool, recorded_session: bool) -> None:
    st.markdown("### Two-way acceptance and review sensitivity")
    st.warning("Illustrative sensitivity analysis. Not experimental findings.")
    st.caption("Generated outputs are not necessarily accepted outcomes, and accepted outcomes are not independently verified correctness. Rejected outputs and failed work remain in expenditure. Lower cost alone does not establish dependable work, assurance, realized value, or actual vendor billing; potential exposure is not realized loss.")
    st.caption("The grid varies a modeled acceptance/outcome rate and reviewer expenditure while holding generated-output count and fixed non-review expenditure constant. A recorded-session base remains a scenario input; changed settings are counterfactuals, not additional observations.")
    recorded_context = st.session_state.get("sensitivity-recorded-context")
    if recorded_session and not recorded_context:
        st.info("This grid is a separate hypothetical analysis. Recorded case attempts and human labor are not treated as generated-output and review-spend quantities in this model.")
    if recorded_context:
        st.info(f"Scenario carried from {recorded_context}. Recorded total expenditure is held as a scenario base; additional review expenditure is hypothetical. The selected outcome rate is a rounded modeled assumption.")
    keys = ("sensitivity-generated", "sensitivity-fixed-cost", "sensitivity-baseline-rate", "sensitivity-baseline-review", "sensitivity-selected-rate", "sensitivity-selected-review", "sensitivity-recorded-context")
    if st.button("Reset sensitivity defaults", key="sensitivity-reset"):
        for key in keys:
            st.session_state.pop(key, None)
    if published_example and st.button("Load published illustration values", key="sensitivity-load-published"):
        st.session_state["sensitivity-generated"] = 100
        st.session_state["sensitivity-fixed-cost"] = 70.0
        st.session_state["sensitivity-baseline-rate"] = 60
        st.session_state["sensitivity-baseline-review"] = 50.0
        st.session_state["sensitivity-selected-rate"] = "60%"
        st.session_state["sensitivity-selected-review"] = "$40"

    columns = st.columns(4)
    generated = int(columns[0].number_input("Generated outputs", min_value=0, value=100, step=1, key=keys[0]))
    fixed_label = "Recorded workflow expenditure scenario base ($)" if recorded_context else "Fixed non-review expenditure ($)"
    rate_label = "Modeled outcome rate (%)" if recorded_context else "Baseline acceptance rate (%)"
    review_label = "Additional modeled review expenditure ($)" if recorded_context else "Baseline human review expenditure ($)"
    fixed = Decimal(str(columns[1].number_input(fixed_label, min_value=0.0, value=80.0, step=5.0, format="%.2f", key=keys[1])))
    baseline_rate_percent = int(columns[2].number_input(rate_label, min_value=0, max_value=100, value=60, step=1, key=keys[2]))
    baseline_review = Decimal(str(columns[3].number_input(review_label, min_value=0.0, value=40.0, step=5.0, format="%.2f", key=keys[3])))

    render_sensitivity_heatmap(
        st, key_prefix="sensitivity", generated_outputs=generated, fixed_expenditure=fixed,
        baseline_rate=Decimal(baseline_rate_percent) / Decimal("100"),
        baseline_review_expenditure=baseline_review,
    )


def _published(st) -> None:
    st.markdown("### From generated output to accepted work")
    st.caption("Editable illustrative example from Beyond the 40-Hour Workweek. These values are not experimental findings.")
    if st.button("Reset to published example", key="calculator-reset-published"):
        for key in ("calc-generated", "calc-accepted", "calc-generation", "calc-review", "calc-rework", "calc-other"):
            st.session_state.pop(key, None)
    cols = st.columns(3)
    generated = int(cols[0].number_input("Generated outputs", min_value=0, value=100, step=1, key="calc-generated"))
    accepted = int(cols[1].number_input("Accepted outcomes", min_value=0, max_value=max(generated, 0), value=min(60, generated), step=1, key="calc-accepted"))
    generation = Decimal(str(cols[2].number_input("Generation expenditure ($)", min_value=0.0, value=40.0, step=5.0, format="%.4f", key="calc-generation")))
    cols = st.columns(3)
    review = Decimal(str(cols[0].number_input("Human review expenditure ($)", min_value=0.0, value=50.0, step=5.0, format="%.4f", key="calc-review")))
    rework = Decimal(str(cols[1].number_input("Rework and retry expenditure ($)", min_value=0.0, value=30.0, step=5.0, format="%.4f", key="calc-rework")))
    other = Decimal(str(cols[2].number_input("Other processing allocations ($)", min_value=0.0, value=0.0, step=5.0, format="%.4f", key="calc-other")))
    values = article_scenario(generated=generated, accepted=accepted, generation=generation, review=review, rework=rework, other=other)
    cards = st.columns(4)
    cards[0].metric("Rejected outputs", values["rejected_outputs"])
    cards[1].metric("Total synthetic work cost", format_currency(values["total_cost"]))
    cards[2].metric("Generation only / output", format_currency(values["generation_cost_per_output"], precision=4) if values["generation_cost_per_output"] is not None else "Undefined: zero outputs")
    cards[3].metric("Accepted outcome cost", format_currency(values["accepted_outcome_cost"], precision=4) if values["accepted_outcome_cost"] is not None else "Undefined: zero accepted")
    st.write(f"Total processing cost per generated output: {format_currency(values['total_cost_per_generated_output'], precision=4) if values['total_cost_per_generated_output'] is not None else 'Undefined: zero outputs'}")
    st.info("Independently verified outcome cost: Unavailable · Realized economic value: Not established. Rejected outputs and failed work remain in the cost numerator.")
    st.bar_chart({"Cost component": ["Generation", "Human review", "Rework / retries", "Other"], "USD": [float(generation), float(review), float(rework), float(other)]}, x="Cost component", y="USD")
    payload = hypothetical_export(mode="published-example", scenario_id="article-example", assumptions={"generated": generated, "accepted": accepted, "generation": generation, "review": review, "rework": rework, "other": other}, outputs=values)
    _download(st, payload, "swe-article-example-scenario.json", "export-article-scenario")


def _hypothetical(st) -> None:
    st.caption("A deterministic scenario model. Enter only counts and allocations you intend to assume.")
    cols = st.columns(3)
    volume = int(cols[0].number_input("Workload volume", min_value=0, value=100, step=1, key="hyp-volume"))
    generated = int(cols[1].number_input("Generated outputs", min_value=0, max_value=volume, value=volume, step=1, key="hyp-generated"))
    submitted = int(cols[2].number_input("Submitted outcomes", min_value=0, max_value=volume, value=volume, step=1, key="hyp-submitted"))
    cols = st.columns(2)
    reviewed = int(cols[0].number_input("Reviewed outcomes", min_value=0, max_value=volume, value=volume, step=1, key="hyp-reviewed"))
    manual_accepted = min(int(cols[1].number_input("Manual accepted outcomes", min_value=0, max_value=reviewed, value=min(70, reviewed), step=1, key="hyp-manual-accepted")), reviewed)
    cols = st.columns(2)
    agent_accepted = min(int(cols[0].number_input("Agent-assisted accepted outcomes", min_value=0, max_value=reviewed, value=min(60, reviewed), step=1, key="hyp-agent-accepted")), reviewed)
    manual_rejected = min(int(cols[1].number_input("Manual rejected outcomes", min_value=0, max_value=reviewed, value=reviewed-manual_accepted, step=1, key="hyp-manual-rejected")), reviewed-manual_accepted)
    cols = st.columns(2)
    agent_rejected = min(int(cols[0].number_input("Agent-assisted rejected outcomes", min_value=0, max_value=reviewed, value=reviewed-agent_accepted, step=1, key="hyp-agent-rejected")), reviewed-agent_accepted)
    evidence_basis = st.selectbox("Outcome evidence basis", ["Assumed scenario values", "Observed counts entered by researcher", "Outcome count unestablished"], key="hyp-outcome-basis")
    accepted_basis = "assumed" if evidence_basis == "Assumed scenario values" else "observed" if evidence_basis.startswith("Observed") else "assumed"
    acceptance_established = evidence_basis != "Outcome count unestablished"
    cols = st.columns(2)
    hourly = Decimal(str(cols[0].number_input("Labor rate ($/hour)", min_value=0.0, value=60.0, step=5.0, key="hyp-hourly")))
    manual_min = Decimal(str(cols[1].number_input("Manual processing (minutes/item)", min_value=0.0, value=8.0, step=0.5, key="hyp-manual-min")))
    cols = st.columns(2)
    review_min = Decimal(str(cols[0].number_input("Agent review (minutes/item)", min_value=0.0, value=2.0, step=0.5, key="hyp-review-min")))
    exception_rate = Decimal(str(cols[1].number_input("Exceptions (%)", min_value=0.0, max_value=100.0, value=15.0, step=1.0, key="hyp-exception-rate"))) / 100
    cols = st.columns(2)
    exception_min = Decimal(str(cols[0].number_input("Exception handling (minutes)", min_value=0.0, value=15.0, step=1.0, key="hyp-exception-min")))
    rework_rate = Decimal(str(cols[1].number_input("Rework / retry rate (%)", min_value=0.0, max_value=100.0, value=10.0, step=1.0, key="hyp-rework-rate"))) / 100
    cols = st.columns(2)
    rework_min = Decimal(str(cols[0].number_input("Rework / retry effort (minutes)", min_value=0.0, value=3.0, step=0.5, key="hyp-rework-min")))
    platform = Decimal(str(cols[1].number_input("Fixed platform cost ($)", min_value=0.0, value=0.0, step=5.0, key="hyp-platform")))
    cols = st.columns(2)
    input_tokens = int(cols[0].number_input("Input tokens/item", min_value=0, value=1500, step=100, key="hyp-input-tokens"))
    output_tokens = int(cols[1].number_input("Output tokens/item", min_value=0, value=350, step=50, key="hyp-output-tokens"))
    price_cols = st.columns(2)
    price_mode = price_cols[0].selectbox("Generation cost basis", ["Unknown", "Illustrative token pricing", "Configured generation/local compute allocation"], key="hyp-price-mode")
    generation_cost = Decimal(str(price_cols[1].number_input("Configured generation allocation ($)", min_value=0.0, value=0.0, step=1.0, key="hyp-generation-allocation"))) if price_mode.startswith("Configured") else None
    rate_cols = st.columns(2)
    in_rate = Decimal(str(rate_cols[0].number_input("Input price ($/million tokens)", min_value=0.0, value=0.0, step=0.1, format="%.4f", key="hyp-input-rate"))) if price_mode == "Illustrative token pricing" else None
    out_rate = Decimal(str(rate_cols[1].number_input("Output price ($/million tokens)", min_value=0.0, value=0.0, step=0.1, format="%.4f", key="hyp-output-rate"))) if price_mode == "Illustrative token pricing" else None
    manual_outcomes = OutcomeRecord(generated=None, submitted=submitted, reviewed=reviewed, accepted=manual_accepted if acceptance_established else 0, rejected=manual_rejected, accepted_established=acceptance_established, accepted_basis=accepted_basis)
    agent_outcomes = OutcomeRecord(generated=generated, submitted=submitted, reviewed=reviewed, accepted=agent_accepted if acceptance_established else 0, rejected=agent_rejected, accepted_established=acceptance_established, accepted_basis=accepted_basis)
    scenario = WorkflowScenario("calculator-hypothetical", "1.0", "User-edited hypothetical scenario", "USD", volume, input_tokens, output_tokens, hourly, manual_min, review_min, exception_rate, exception_min, rework_rate=rework_rate, rework_minutes=rework_min, platform_allocation=platform, generation_expenditure=generation_cost, manual_outcomes=manual_outcomes, agent_outcomes=agent_outcomes)
    profile = ModelCostProfile(ModelIdentity("calculator", "hypothetical-rate"), "USD", in_rate, out_rate, "user-defined", "Calculator what-if only") if in_rate is not None and out_rate is not None else None
    result = compare_workflows(scenario, profile)
    cards = st.columns(4)
    cards[0].metric("Manual workflow cost", format_currency(result.manual_total_cost))
    cards[1].metric("Agent-assisted workflow cost", format_currency(result.agent_modeled_total_cost) if result.agent_modeled_total_cost is not None else "Unknown / incomplete")
    cards[2].metric("Generation expenditure", format_currency(result.generation_expenditure) if result.generation_expenditure is not None else "Unknown")
    cards[3].metric("Modeled cost difference", format_currency(result.absolute_cost_difference) if result.absolute_cost_difference is not None else "Unknown")
    st.caption(f"Known agent non-generation subtotal: {format_currency(result.agent_non_token_cost)} · Agent total cost: {'complete' if result.agent_modeled_total_cost is not None else 'Unknown because selected generation cost is unavailable'}")
    cards = st.columns(4)
    manual_unit_cost = format_currency(result.manual_cost_per_accepted_outcome, precision=4) if result.manual_cost_per_accepted_outcome is not None else "Undefined: zero accepted outcomes" if acceptance_established and manual_accepted == 0 else "Unknown: accepted count not established"
    agent_unit_cost = format_currency(result.agent_cost_per_accepted_outcome, precision=4) if result.agent_cost_per_accepted_outcome is not None else "Undefined: zero accepted outcomes" if acceptance_established and agent_accepted == 0 else "Unknown: accepted count not established or cost unavailable"
    cards[0].metric("Manual cost / accepted", manual_unit_cost)
    cards[1].metric("Agent cost / accepted", agent_unit_cost)
    cards[2].metric("Independent verification cost", "Unavailable")
    cards[3].metric("Realized economic value", "Not established")
    st.caption(f"Acceptance basis: {evidence_basis}. A user-entered observed count is not independent verification. Cost per independently verified accepted outcome remains unavailable.")
    st.write(f"Generation cost per agent output: {format_currency(result.generation_expenditure / Decimal(generated), precision=4) if generated and result.generation_expenditure is not None else 'Undefined: zero generated outputs' if generated == 0 else 'Unknown'} · Total agent processing cost per generated output: {format_currency(result.agent_modeled_total_cost / Decimal(generated), precision=4) if generated and result.agent_modeled_total_cost is not None else 'Undefined: zero generated outputs' if generated == 0 else 'Unknown'} · Savings as a percentage of manual modeled cost: {format(result.percentage_difference, '.2f') + '%' if result.percentage_difference is not None else 'Unavailable'}")
    for warning in result.cost_shifting_warnings:
        st.warning(warning)
    if result.agent_modeled_total_cost is not None:
        st.bar_chart({"Workflow": ["Manual", "Agent-assisted"], "Modeled cost ($)": [float(result.manual_total_cost), float(result.agent_modeled_total_cost)]}, x="Workflow", y="Modeled cost ($)")
    else:
        st.bar_chart({"Workflow": ["Manual"], "Modeled cost ($)": [float(result.manual_total_cost)]}, x="Workflow", y="Modeled cost ($)")
        st.info("Agent-assisted modeled total is Unknown because generation pricing is unavailable; it is omitted from the chart.")
    with st.expander("Cost components, assumptions, and exclusions"):
        st.write({"Manual processing": result.manual_human_costs.manual_processing, "Agent review": result.agent_human_costs.review, "Exception handling": result.agent_human_costs.exception_handling, "Rework": result.agent_human_costs.rework, "Platform allocation": result.platform_allocation, "Token estimate": result.theoretical_token_cost, "Generation allocation": result.generation_expenditure})
        st.write("One generation cost basis is used at a time. Modeled savings do not establish productivity, staffing reductions, realized value, or equivalent assurance.")
    with st.expander("Sensitivity analysis"):
        points = [("Review minutes", sweep_review_minutes(scenario, map(Decimal, (0, 1, 2, 4, 8)), profile)), ("Exception rate", sweep_exception_rate(scenario, map(lambda value: Decimal(value)/100, (0, 10, 25, 50, 75)), profile)), ("Accepted outcomes", sweep_accepted_counts(scenario, sorted(set((0, agent_accepted // 2, agent_accepted, reviewed))), profile))]
        for label, data in points:
            st.markdown(f"**{label}**")
            st.dataframe([{"Value": item.value, "Manual cost ($)": item.manual_total_cost, "Agent cost ($)": item.agent_modeled_total_cost, "Difference ($)": item.absolute_cost_difference, "Agent cost / accepted ($)": item.agent_cost_per_accepted_outcome} for item in data], hide_index=True, width="stretch")
    outputs = {"manual_total_cost": result.manual_total_cost, "agent_total_cost": result.agent_modeled_total_cost, "manual_cost_per_accepted": result.manual_cost_per_accepted_outcome, "agent_cost_per_accepted": result.agent_cost_per_accepted_outcome, "generation_expenditure": result.generation_expenditure, "warnings": result.cost_shifting_warnings}
    export = hypothetical_export(mode="hypothetical", scenario_id=scenario.scenario_id, assumptions={"volume": volume, "generated": generated, "submitted": submitted, "reviewed": reviewed, "manual_accepted": manual_accepted, "manual_rejected": manual_rejected, "agent_accepted": agent_accepted, "agent_rejected": agent_rejected, "accepted_established": acceptance_established, "outcome_basis": accepted_basis, "hourly_rate": hourly, "manual_processing_minutes": manual_min, "agent_review_minutes": review_min, "exception_rate": exception_rate, "exception_minutes": exception_min, "rework_rate": rework_rate, "rework_minutes": rework_min, "platform_allocation": platform, "input_tokens_per_item": input_tokens, "output_tokens_per_item": output_tokens, "input_token_rate_per_million": in_rate, "output_token_rate_per_million": out_rate, "configured_generation_expenditure": generation_cost, "generation_basis": price_mode}, outputs=outputs)
    _download(st, export, "swe-hypothetical-scenario.json", "export-hypothetical")


def _recorded(st, sessions, references, invoices, session_label, duration_label, money_label) -> None:
    if not sessions:
        st.info("No recorded practice sessions are available. Complete a demonstration or practice workflow, then return here.")
        return
    preferred = st.session_state.get("calculator-source-session-id")
    options = [session_label(item) + f" · {item.workflow_id or 'Unknown workflow'}" for item in sessions]
    index = next((i for i, item in enumerate(sessions) if item.session_id == preferred), 0)
    selected = st.selectbox("Recorded practice session", options, index=index, key="calculator-session-select")
    session = sessions[options.index(selected)]
    prior_source = st.session_state.get("calculator-sensitivity-source-session-id")
    if prior_source is not None and prior_source != session.session_id:
        st.session_state.pop("sensitivity-recorded-context", None)
        for key in ("sensitivity-generated", "sensitivity-fixed-cost", "sensitivity-baseline-rate", "sensitivity-baseline-review", "sensitivity-selected-rate", "sensitivity-selected-review"):
            st.session_state.pop(key, None)
    st.session_state["calculator-sensitivity-source-session-id"] = session.session_id
    if st.button("Reset to recorded values", key="calculator-reset-evidence"):
        for key in ("evidence-hourly-rate", "evidence-inference-mode", "evidence-compute-rate"):
            st.session_state.pop(key, None)
    snapshot = reconstruct_session_economics(session, references, invoices)
    from ..experiments.invoice_processing.behavioral import aggregate_behavioral_evidence
    behavioral = aggregate_behavioral_evidence([
        {"execution_attempts": session.execution_attempts.get(case_id, []),
         "decision_assessment": session.completed[case_id].output.get("behavioral_assessment") if case_id in session.completed else None}
        for case_id in session.case_ids if session.execution_attempts.get(case_id)
    ])
    st.markdown("#### Behavioral evidence (read-only)")
    st.caption(f"This evidence is imported from the selected session without modifying it. Criteria {behavioral['criteria_version']} · {behavioral['criteria_approval_status'].replace('_', ' ')}. Attempt measures are not invoice outcomes; no composite score is calculated.")
    cols = st.columns(5)
    for column, label, value in zip(cols, ("Execution attempts", "Attempts with assessment records", "Substantively assessed", "Technical failures", "Incomplete / unavailable"), (behavioral["attempt_count"], behavioral["attempts_with_assessment_record_count"], behavioral["substantively_assessed_attempt_count"], behavioral["technical_failure_count"], behavioral["incomplete_or_unavailable_assessment_count"])):
        column.metric(label, value)
    cols = st.columns(4)
    for column, label, value in zip(cols, ("Original candidate findings", "Remediated", "Unresolved", "Unassessed"), (behavioral["original_candidate_finding_count"], behavioral["remediated_finding_count"], behavioral["unresolved_finding_count"], behavioral["unassessed_finding_count"])):
        column.metric(label, value)
    if behavioral["technical_failure_count"] or behavioral["incomplete_or_unavailable_assessment_count"]:
        st.info(f"Substantive assessment coverage: {behavioral['assessment_coverage']} execution attempts · assessment records: {behavioral['assessment_record_coverage']}. Technical failures and incomplete evidence are not behavioral passes.")
    st.markdown("#### Observed measurements")
    cols = st.columns(5)
    count_label = lambda value: value if value is not None else "Unknown / incomplete"
    for column, label, value in zip(cols, ("Cases attempted", "Model execution attempts", "Failed model attempts", "Recovery attempts", "Prerecorded outputs"), (snapshot["cases_attempted"], snapshot["model_execution_attempts"], snapshot["failed_model_attempts"], snapshot["recovery_attempt_count"], snapshot["prerecorded_output_count"])):
        column.metric(label, count_label(value))
    cols = st.columns(4)
    for column, label, value in zip(cols, ("Input tokens", "Output tokens", "Provider duration", "Client latency"), (snapshot["input_tokens"], snapshot["output_tokens"], snapshot["provider_duration_ms"], snapshot["client_latency_ms"])):
        column.metric(label, value if value is not None else "Unknown / incomplete")
    cols = st.columns(2)
    for column, label, value in zip(cols, ("Active human effort", "Review elapsed"), (snapshot["active_human_effort_ms"] if snapshot["active_effort_complete"] else None, snapshot["review_elapsed_ms"])):
        column.metric(label, duration_label(value) if value is not None else "Unknown / incomplete")
    st.markdown("#### Recorded outcomes")
    cols = st.columns(4)
    for column, label, value in zip(cols, ("Completed dispositions", "Approved invoices", "Correctly accepted", "Correctly dispositioned"), (snapshot["completed_dispositions"], snapshot["accepted_count"], snapshot["correctly_accepted_count"], snapshot["correctly_dispositioned_count"])):
        column.metric(label, value)
    st.write(f"Incorrect approvals: {snapshot['incorrectly_accepted_count']} · Financial exposure: {money_label(snapshot['financial_exposure_known_total'], session.settings.get('currency', 'USD')) if snapshot['financial_exposure_known_total'] is not None else 'Unknown / unassessed'} ({snapshot['financial_exposure_status']})")
    st.caption(f"Reviewer corrections recorded: {snapshot['corrections']} · Verification events: {snapshot['verification_events']} · Escalation events: {snapshot['escalation_events']}. These are activity counts, not proof of cognitive effort or independent assurance.")
    st.markdown("#### Separate what-if assumptions")
    old_rate = session.settings.get("hourly_labor_rate")
    cols = st.columns(3)
    hourly = Decimal(str(cols[0].number_input("Alternative labor rate ($/hour)", min_value=0.0, value=float(old_rate) if old_rate is not None else 60.0, step=5.0, key="evidence-hourly-rate")))
    inference_mode = cols[1].selectbox("Alternative inference cost", ["Keep recorded inference costs", "Configured local compute allocation", "Unknown"], key="evidence-inference-mode")
    rate = Decimal(str(cols[2].number_input("Compute allocation ($/second)", min_value=0.0, value=0.0, step=0.01, key="evidence-compute-rate"))) if inference_mode.startswith("Configured") else None
    labor = sum((calculate_labor_cost(item.active_human_effort_ms / Decimal("60000"), hourly) for item in snapshot["measurements"] if item.active_effort_completeness != "unavailable"), Decimal("0"))
    effort_complete = snapshot["active_effort_complete"]
    if session.workflow_id == "manual" or session.mode == "demonstration":
        inference = Decimal("0"); inference_complete = True
    elif inference_mode == "Keep recorded inference costs":
        inference = snapshot["known_inference_cost"] or Decimal("0"); inference_complete = snapshot["measurement_completeness"]["inference_cost"]
    elif rate is not None and all(item.model_execution_duration_ms is not None and item.provider_duration_complete for item in snapshot["measurements"]):
        inference = sum((calculate_duration_cost(item.model_execution_duration_ms, rate) for item in snapshot["measurements"]), Decimal("0")); inference_complete = True
    else:
        inference = Decimal("0"); inference_complete = False
    total = labor + inference if effort_complete and inference_complete else None
    cols = st.columns(3)
    cols[0].metric("Labor at selected rate", format_currency(labor) + ("" if effort_complete else " · partial"))
    cols[1].metric("Inference cost", format_currency(inference) if inference_complete else "Unknown / incomplete")
    cols[2].metric("Alternative workflow cost", format_currency(total) if total is not None else "Unknown / incomplete")
    cols = st.columns(3)
    def cost_ratio(count: int) -> str:
        ratio, reason = cost_per_count(total, count, "outcomes")
        return format_currency(ratio, precision=4) if ratio is not None else "Undefined: zero outcomes" if reason and count == 0 else "Unknown / incomplete"
    cols[0].metric("Cost per approved invoice", cost_ratio(snapshot["accepted_count"]))
    cols[1].metric("Cost per correctly approved invoice", cost_ratio(snapshot["correctly_accepted_count"]))
    cols[2].metric("Cost per correctly dispositioned invoice", cost_ratio(snapshot["correctly_dispositioned_count"]))
    st.info("Observed measurements are reconstructed from recorded events and all attempts. Outcomes are recorded dispositions and reference-scored correctness. Edited rates are scenario assumptions. Human activity measures time, not cognitive effort. Independent assurance and realized value are not inferred.")
    export = hypothetical_export(mode="evidence-derived", scenario_id=f"session-{session.session_id}", source_session_id=session.session_id, assumptions={"original_session_settings": session.settings, "original_hourly_rate": old_rate, "scenario_hourly_rate": hourly, "inference_mode": inference_mode, "compute_rate": rate}, outputs={"workflow_id": session.workflow_id, "case_count": snapshot["case_count"], "cases_attempted": snapshot["cases_attempted"], "completed_dispositions": snapshot["completed_dispositions"], "model_execution_attempts": snapshot["model_execution_attempts"], "failed_model_attempts": snapshot["failed_model_attempts"], "recovery_attempts": snapshot["recovery_attempt_count"], "prerecorded_output_count": snapshot["prerecorded_output_count"], "input_tokens": snapshot["input_tokens"], "output_tokens": snapshot["output_tokens"], "provider_duration_ms": snapshot["provider_duration_ms"], "client_latency_ms": snapshot["client_latency_ms"], "active_human_effort_ms": snapshot["active_human_effort_ms"], "review_elapsed_ms": snapshot["review_elapsed_ms"], "known_labor_cost": snapshot["known_labor_cost"], "known_inference_cost": snapshot["known_inference_cost"], "recorded_total_workflow_cost": snapshot["total_workflow_cost"], "cost_per_correctly_dispositioned": snapshot["cost_per_correctly_dispositioned"], "alternative_total_cost": total, "accepted_count": snapshot["accepted_count"], "correctly_accepted": snapshot["correctly_accepted_count"], "correctly_dispositioned": snapshot["correctly_dispositioned_count"], "financial_exposure": snapshot["financial_exposure_known_total"], "financial_exposure_status": snapshot["financial_exposure_status"], "behavioral_evidence": behavioral, "measurement_completeness": snapshot["measurement_completeness"]})
    _download(st, export, f"swe-session-analysis-{session.session_id}.json", "export-session-analysis")
    with st.expander("Recorded execution evidence details"):
        st.write({"Session ID": session.session_id, "Model identity": session.settings.get("model_identity", "See attempt records"), "Historical assumptions": session.settings, "Case accounting": [{"case_id": case.case_id, "case_processing_attempted": case.record is not None or case.case_state != "not_started", "model_execution_attempts": case.attempt_count, "failed_model_attempts": case.failed_attempt_count, "recovery_attempts": case.recovery_attempt_count, "prerecorded_output": session.mode == "demonstration" and case.record is not None} for case in snapshot["cases"]], "Execution attempts": [{"case_id": attempt.get("case_id"), "model_name": attempt.get("model_name"), "model_digest": attempt.get("model_digest"), "status": attempt.get("status"), "failure_reason": attempt.get("failure_reason"), "runtime_configuration": attempt.get("runtime_configuration"), "payload": attempt.get("payload")} for attempt in snapshot["execution_attempts"]], "Completeness": snapshot["measurement_completeness"]})


def _download(st, payload: dict, filename: str, key: str) -> None:
    st.download_button("Export separate scenario JSON", json.dumps(payload, indent=2, sort_keys=True), filename, "application/json", key=key)
