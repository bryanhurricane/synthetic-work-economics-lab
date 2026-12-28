"""Human-centered workbench for authored practice and evaluation readiness.

Formal freeze and controlled execution remain gated by separate protocol
authorization; this UI does not offer an unrestricted unlock.
"""

from __future__ import annotations

import os
import json
import hashlib
import inspect
import time
import uuid
from dataclasses import replace
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

from synthetic_work_economics.experiments.invoice_processing import (
    AgentAssistedWorkflow, DecisionRecord, ExecutionAttemptRecord, Decision, EscalationReason,
    Applicability, FieldClassification, FieldState, LocalComputeCostAssumptions, ManualWorkflow,
    OllamaAgentExecutor, WorkflowOutput, WorkflowRun, EventLog, WorkbenchStore, contract_from_dict,
    contract_to_dict, derived_measurement_export, load_practice_invoices, load_practice_references, new_session,
    now_utc, reconstruct_session_results, scoring_explanation, summarize_batch, verify_session_evidence,
    EvaluationCoordinator, EvaluationStore, EvaluationRecipe, generate_authorized_population, load_authored_recipe_file,
    LifecycleError, LifecycleStage, RESEARCH_DECISIONS, RESEARCH_DECISION_GUIDANCE,
    grounding_report_from_dict, validation_report_from_dict, validate_workflow_output, ground_workflow_output, sha256_commitment,
    workflow_cost,
)
from synthetic_work_economics.experiments.invoice_processing.behavioral import (
    after_action_summary,
    assess_initial_behavior,
    assessment_from_dict,
    assessment_to_dict,
    aggregate_behavioral_evidence,
    resolve_assessment,
)
from synthetic_work_economics.experiments.invoice_processing.workbench import SessionConflictError
from synthetic_work_economics.experiments.invoice_processing.contracts import FIELD_REGISTRY
from synthetic_work_economics.experiments.invoice_processing.scoring import SCORING_SEMANTICS_VERSION
from synthetic_work_economics.experiments.invoice_processing.scoring import score_workflow_output
from synthetic_work_economics.experiments.invoice_processing.rules import PO_THRESHOLD, PRECEDENCE, evaluate_invoice, calculate_financial_exposure
from synthetic_work_economics.experiments.invoice_processing import illustrative_profile
from synthetic_work_economics.ollama import OllamaProvider
from synthetic_work_economics.ollama import (
    MODEL_CATALOG_REVIEWED,
    MODEL_CATALOG_SOURCE,
    MODEL_CATALOG_VERSION,
    OllamaClient,
    available_model_catalog,
    check_ollama_readiness,
    endpoint_is_local,
    list_managed_models,
    ollama_operations,
    validate_model_identifier,
)
from synthetic_work_economics.providers.base import ExecutionRecord
from synthetic_work_economics.economics.costs import calculate_labor_cost
from synthetic_work_economics.economics.formatting import format_currency
from synthetic_work_economics.economics.workbench import render_economics_calculator, render_recorded_sensitivity
from synthetic_work_economics.models import ModelIdentity
from synthetic_work_economics.experiments.invoice_processing.economics import reconstruct_session_economics
from synthetic_work_economics.experiments.invoice_processing.evaluation_runtime import ControlledWorkflowRunner, frozen_executor_costing
from synthetic_work_economics.experiments.invoice_processing.development_rehearsal import start_development_rehearsal
from synthetic_work_economics.experiments.invoice_processing.workflows import AgentExecution
from synthetic_work_economics.experiments.invoice_processing.ollama_workflow import SYSTEM_PROMPT, AgentOutputError
from synthetic_work_economics.experiments.invoice_processing.rules import evaluate_invoice
from synthetic_work_economics.experiments.invoice_processing.workflows import output_from_evaluation
from synthetic_work_economics.experiments.invoice_processing.dependency_lock import verify_dependency_lock
from synthetic_work_economics.experiments.invoice_processing.evaluation_configuration import collect_frozen_configuration


REASON_LABELS = {
    "MISSING_REQUIRED_FIELD": "Missing required information",
    "MISSING_DOCUMENTATION": "Missing supporting documentation",
    "AMBIGUOUS_LINE_ITEM": "Ambiguous line item",
    "ARITHMETIC_DISCREPANCY": "Arithmetic discrepancy",
    "FIELD_MISMATCH": "Field mismatch",
    "BUSINESS_RULE_CONFLICT": "Business rule conflict",
}
REASON_HELP = {
    "MISSING_REQUIRED_FIELD": "A material field required for dependable processing is absent or unusable.",
    "MISSING_DOCUMENTATION": "Required supporting evidence is absent or incomplete.",
    "AMBIGUOUS_LINE_ITEM": "A line item cannot be interpreted unambiguously.",
    "ARITHMETIC_DISCREPANCY": "Amounts, quantities, subtotal, tax or total do not reconcile within permitted rounding.",
    "FIELD_MISMATCH": "Related invoice or supporting-document values conflict.",
    "BUSINESS_RULE_CONFLICT": "A controlled business rule prevents dependable acceptance.",
}

WORKFLOW_FAILURE_LABELS = {
    "timeout": "The client request timed out.",
    "provider_failure": "The provider request failed.",
    "invalid_json": "The provider completed, but its response was not valid JSON.",
    "invalid_output": "The response did not match the required output structure.",
    "contract_validation": "The response failed output contract validation.",
}


class _EvaluationDevelopmentMockExecutor:
    """Rule-generated provider stub, enabled only for explicit dev rehearsals."""
    system_prompt = SYSTEM_PROMPT
    context_window = None
    seed = None
    timeout_seconds = 30

    def __init__(self, model_name: str, digest: str, *, fail_once: bool = False):
        self.model_name = model_name
        self.model_identity = ModelIdentity("mock", model_name, digest=digest, parameter_size="fixture", quantization="fixture")
        self.fail_once = fail_once

    def execute(self, invoice, *, attempt: int):
        failed = self.fail_once
        self.fail_once = False
        record = ExecutionRecord(
            provider_id="development-fixture-mock", provider_model_id=self.model_name,
            model_display_name=self.model_name, model_version_or_digest=self.model_identity.digest,
            input_tokens=None, output_tokens=None, input_token_source="unavailable", output_token_source="unavailable",
            load_duration_ms=Decimal("0"), prompt_eval_duration_ms=Decimal("2"), generation_duration_ms=Decimal("3"), total_duration_ms=Decimal("5"),
            status="error" if failed else "completed", timestamp_utc=now_utc(), workload_id=invoice.case_id,
            run_id=f"development-{invoice.case_id}-{attempt}", response_text=None if failed else "development fixture response",
            error_type="timeout" if failed else None, error_message="simulated development timeout" if failed else None,
            client_elapsed_ms=Decimal("6"), model_parameter_size="fixture", model_quantization="fixture",
            runtime_configuration={"development_fixture_mock": True},
        )
        if failed:
            raise AgentOutputError("simulated development timeout", record, failure_type="timeout", inference_cost=Decimal("0.001"))
        return AgentExecution(output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice)), record, Decimal("0.001"))


def _evaluation_checkpoint(coordinator, run_id: str, status: str, actor: str, measurement: Mapping[str, Any], note: str = "") -> None:
    coordinator.transition(run_id, "checkpoint_active_case", status=status, actor=actor, note=note, review_measurement=dict(measurement))


def _evaluation_review_timer(st, coordinator, record, actor: str) -> tuple[Decimal, Decimal | None, str] | None:
    active = record.active_case
    case_id = active["case_id"]
    run_id = record.run_id
    key = f"controlled-review-timer:{run_id}:{case_id}"
    saved = active.get("review_measurement", {})
    timer = st.session_state.get(key)
    if timer is None:
        initial_status = saved.get("timer_status", "not_started")
        if saved.get("timer_status") == "active":
            saved = {**saved, "timer_status": "interrupted", "active_effort_completeness": "partial", "review_elapsed_ms": None, "elapsed_completeness": "unavailable"}
            _evaluation_checkpoint(coordinator, run_id, "interrupted", actor, saved, "Browser or process state was lost during an active review interval.")
            initial_status = "interrupted"
        elapsed_value = saved.get("review_elapsed_ms")
        elapsed_complete = initial_status == "not_started" or saved.get("elapsed_completeness") == "complete"
        effort_completeness = saved.get("active_effort_completeness", "partial" if initial_status == "interrupted" else "complete")
        timer = {"started": None, "last": None, "active_ms": Decimal(str(saved.get("active_human_effort_ms", "0"))), "elapsed_ms": Decimal(str(elapsed_value)) if elapsed_value is not None else (Decimal("0") if elapsed_complete else None), "elapsed_complete": elapsed_complete, "effort_completeness": effort_completeness, "status": initial_status}
        st.session_state[key] = timer
    now = time.monotonic()
    if timer["started"] is None:
        if timer["status"] in {"paused", "interrupted"}:
            st.warning("Review timing was interrupted. Saved active effort is retained as a partial lower bound; elapsed completeness remains unavailable.")
            if not st.button("Resume assigned review", key=f"{key}-resume"):
                return None
        elif not st.button("Begin assigned review", key=f"{key}-begin", type="primary"):
            st.info("Begin timing before reviewing or editing this assigned invoice.")
            return None
        timer["started"] = now
        timer["last"] = now
        timer["status"] = "active"
        st.session_state["controlled-evaluation-active-timer-key"] = key
        measurement = {"active_human_effort_ms": str(timer["active_ms"]), "active_effort_completeness": timer["effort_completeness"], "review_elapsed_ms": str(timer["elapsed_ms"]) if timer["elapsed_ms"] is not None else None, "elapsed_completeness": "complete" if timer["elapsed_complete"] else "unavailable", "timer_status": "active"}
        _evaluation_checkpoint(coordinator, run_id, "active", actor, measurement)
        st.rerun()
        return None
    delta = max(0.0, now - timer["last"])
    timer["active_ms"] += Decimal(str(delta * 1000)).quantize(Decimal("0.01"))
    if timer["elapsed_ms"] is not None:
        timer["elapsed_ms"] = Decimal(str(timer["elapsed_ms"])) + Decimal(str(delta * 1000)).quantize(Decimal("0.01"))
    timer["last"] = now
    if st.button("Pause assigned review", key=f"{key}-pause"):
        timer["started"] = None
        timer["status"] = "paused"
        measurement = {"active_human_effort_ms": str(timer["active_ms"]), "active_effort_completeness": timer["effort_completeness"], "review_elapsed_ms": str(timer["elapsed_ms"]) if timer["elapsed_ms"] is not None else None, "elapsed_completeness": "complete" if timer["elapsed_complete"] else "unavailable", "timer_status": "paused"}
        _evaluation_checkpoint(coordinator, run_id, "paused", actor, measurement, "Researcher paused assigned review.")
        st.rerun()
        return None
    measurement = {"active_human_effort_ms": str(timer["active_ms"]), "active_effort_completeness": timer["effort_completeness"], "review_elapsed_ms": str(timer["elapsed_ms"]) if timer["elapsed_ms"] is not None else None, "elapsed_completeness": "complete" if timer["elapsed_complete"] else "unavailable", "timer_status": "active"}
    _evaluation_checkpoint(coordinator, run_id, "active", actor, measurement)
    st.session_state["controlled-evaluation-active-timer-key"] = key
    effort = timer["active_ms"]
    elapsed = Decimal(str(timer["elapsed_ms"])) if timer["elapsed_ms"] is not None else None
    return effort, elapsed, timer["effort_completeness"]


def _pause_controlled_evaluation_timer(st) -> None:
    key = st.session_state.get("controlled-evaluation-active-timer-key")
    timer = st.session_state.get(key) if key else None
    if not key or not timer or timer.get("started") is None:
        return
    delta = max(0.0, time.monotonic() - timer["last"])
    timer["active_ms"] += Decimal(str(delta * 1000)).quantize(Decimal("0.01"))
    if timer["elapsed_ms"] is not None:
        timer["elapsed_ms"] = Decimal(str(timer["elapsed_ms"])) + Decimal(str(delta * 1000)).quantize(Decimal("0.01"))
    timer["started"] = None
    timer["status"] = "paused"
    _, run_id, case_id = key.split(":", 2)
    store = EvaluationStore()
    coordinator = EvaluationCoordinator(store)
    record = store.load(run_id)
    if record.active_case and record.active_case.get("case_id") == case_id:
        measurement = {"active_human_effort_ms": str(timer["active_ms"]), "active_effort_completeness": timer["effort_completeness"], "review_elapsed_ms": str(timer["elapsed_ms"]) if timer["elapsed_ms"] is not None else None, "elapsed_completeness": "complete" if timer["elapsed_complete"] else "unavailable", "timer_status": "paused"}
        _evaluation_checkpoint(coordinator, run_id, "paused", "evaluation workbench", measurement, "Paused when researcher navigated away from Evaluation.")
    st.session_state.pop("controlled-evaluation-active-timer-key", None)


def _render_controlled_evaluation_case(st, coordinator: EvaluationCoordinator, store: EvaluationStore, record) -> None:
    if record.run_kind not in {"development_fixture", "formal_evaluation"}:
        st.error("This lifecycle record is not authorized for controlled case execution. No case was exposed.")
        return
    runner = ControlledWorkflowRunner(coordinator)
    actor = st.text_input("Researcher / reviewer identity", key="evaluation-reviewer-identity", help="Saved with each reviewer action. Identity entry is administrative and is outside the active review timer.")
    config_hash = record.frozen_configuration_sha256
    if not record.active_case:
        assignment = record._next_assignment()
        if assignment is None:
            st.info("All assignments are terminal. The next authorized action is to lock the complete execution record.")
            expected = f"LOCK RESULTS {record.run_id}"
            confirm = st.text_input(f"Type {expected}", key=f"evaluation-lock-confirm-{record.run_id}")
            if st.button("Lock all terminal decisions", key=f"evaluation-lock-{record.run_id}", disabled=not (actor and confirm == expected)):
                try:
                    coordinator.transition(record.run_id, "lock_execution", actor=actor, explicit_confirmation=confirm)
                    st.rerun()
                except (ValueError, LifecycleError) as exc:
                    st.error(f"Execution could not be locked: {exc}")
            return
        st.markdown("#### Next frozen assignment")
        st.write(f"Block **{assignment['block_id']}** · workflow **{assignment['workflow_id']}** · position **{assignment['presentation_position']}**")
        st.caption("The invoice is not shown until the assigned case is explicitly begun.")
        if st.button("Begin next assigned invoice", key=f"evaluation-begin-case-{record.run_id}-{assignment['case_id']}", type="primary", disabled=not actor):
            try:
                runner.begin_or_resume(record.run_id, actor=actor, current_configuration_sha256=config_hash)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Assigned case could not begin: {exc}")
        return

    view = runner.assigned_case(record.run_id)
    st.markdown("#### Controlled case review")
    st.write(f"Block **{view.block_id}** · workflow **{view.workflow_id}** · assigned case **{view.case_id}** · position **{view.presentation_position}**")
    st.progress(min(1.0, len(record.terminal_cases) / 24), text=f"{len(record.terminal_cases)} of 24 terminal cases")
    st.caption("No category, matched partner, expected outcome, or reference score is provided before release.")
    if record.active_case.get("status") in {"paused", "interrupted"}:
        st.warning("This assigned case has a saved interruption or pause checkpoint. Resume explicitly to continue.")
        if st.button("Resume assigned case", key=f"evaluation-resume-case-{record.run_id}-{view.case_id}", disabled=not actor):
            try:
                runner.begin_or_resume(record.run_id, actor=actor, current_configuration_sha256=config_hash)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Case could not be resumed: {exc}")
        return
    if view.workflow_id == "manual":
        timing = _evaluation_review_timer(st, coordinator, store.load(record.run_id), actor or "evaluation workbench")
        if timing is None:
            return
        _render_source(st, view.invoice)
        _render_business_rules(st)
        output, action = _output_editor(st, view.invoice, "manual", key_prefix=f"evaluation-{record.run_id}-{view.case_id}-manual")
        if output is not None:
            try:
                runner.submit_manual(record.run_id, output, actor=actor, current_configuration_sha256=config_hash, active_human_effort_ms=timing[0], review_elapsed_ms=timing[1], active_effort_completeness=timing[2])
                st.session_state.pop(f"controlled-review-timer:{record.run_id}:{view.case_id}", None)
                st.session_state.pop("controlled-evaluation-active-timer-key", None)
                st.success(f"Locked {action} for assigned case {view.case_id}.")
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Submission was blocked: {exc}")
        return

    attempts = list(view.attempts)
    if attempts:
        with st.expander("Preserved model execution attempts", expanded=False):
            st.dataframe([{**{key: item.get(key) for key in ("attempt_sequence", "model_name", "model_digest", "status", "failure_reason", "recovery_reason", "input_tokens", "output_tokens", "provider_duration_ms", "client_elapsed_ms")}, "inference_cost": format_currency(item.get("inference_cost"), include_currency_code=True)} for item in attempts], hide_index=True)
            for item in attempts:
                with st.expander(f"Attempt {item.get('attempt_sequence')} raw evidence", expanded=False):
                    st.json(item)

    if view.provisional_output is None:
        frozen = record.frozen_configuration or {}
        primary = frozen.get("model", {})
        replacements = primary.get("approved_replacements", ()) if isinstance(primary, Mapping) else ()
        attempted_digests = {item.get("model_digest") for item in attempts}
        is_dev = record.run_kind == "development_fixture"
        mock_enabled = is_dev and os.environ.get("SWE_EVALUATION_MOCK_PROVIDER", "0").lower() in {"1", "true", "yes"}
        recovery_reason = None
        fail_once = False
        executor = None
        if is_dev and mock_enabled:
            choices = [{"identifier": primary.get("identifier"), "digest": primary.get("digest")}, *[dict(item) for item in replacements]]
            if attempts:
                choices = [item for item in choices if item.get("digest") not in attempted_digests]
                reason_values = frozen.get("retry_policy", {}).get("recovery_reasons", ())
                selected_reason = st.selectbox("Authorized recovery reason", ["Choose a recovery reason", *reason_values], key=f"evaluation-recovery-reason-{record.run_id}-{view.case_id}") if reason_values else "Choose a recovery reason"
                recovery_reason = selected_reason if selected_reason != "Choose a recovery reason" else None
            labels = [f"{item['identifier']} · {item['digest']}" for item in choices]
            selected = st.selectbox("Development mock model identity", ["Choose an explicitly authorized model", *labels], key=f"evaluation-mock-model-{record.run_id}-{view.case_id}")
            choice = choices[labels.index(selected)] if selected in labels else None
            fail_once = st.checkbox("Simulate a timeout on this attempt", value=False, key=f"evaluation-mock-timeout-{record.run_id}-{view.case_id}") if not attempts else False
            if choice:
                executor = _EvaluationDevelopmentMockExecutor(choice["identifier"], choice["digest"], fail_once=fail_once)
            st.caption("This provider stub is available only for a development_fixture run and tests interface behavior; it is not model evidence.")
        elif frozen.get("model", {}).get("provider") == "ollama" and (not is_dev or os.environ.get("SWE_ENABLE_DEVELOPMENT_LIVE_PROVIDER", "0").lower() in {"1", "true", "yes"}):
            endpoint = _ollama_endpoint()
            if not endpoint_is_local(endpoint):
                st.error("Live development execution requires the administrator-configured loopback Ollama endpoint.")
            else:
                try:
                    inventory = tuple(item for item in list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=10)) if item.digest)
                except Exception as exc:
                    inventory = ()
                    st.error(f"Installed local models could not be verified: {exc}")
                model_config = frozen.get("model", {})
                choices = [{"identifier": model_config.get("identifier"), "digest": model_config.get("digest")}, *[dict(item) for item in model_config.get("approved_replacements", ())]]
                attempted_digests = {item.get("model_digest") for item in attempts}
                if attempts:
                    choices = [item for item in choices if item.get("digest") not in attempted_digests]
                    reason_values = frozen.get("retry_policy", {}).get("recovery_reasons", ())
                    selected_reason = st.selectbox("Authorized recovery reason", ["Choose a recovery reason", *reason_values], key=f"evaluation-recovery-reason-{record.run_id}-{view.case_id}") if reason_values else "Choose a recovery reason"
                    recovery_reason = selected_reason if selected_reason != "Choose a recovery reason" else None
                labels = [f"{item['identifier']} · {item['digest']}" for item in choices]
                selected = st.selectbox("Installed local Ollama model", ["Choose an explicitly configured model", *labels], key=f"evaluation-live-model-{record.run_id}-{view.case_id}")
                choice = choices[labels.index(selected)] if selected in labels else None
                installed = next((item for item in inventory if choice and (item.name, item.digest) == (choice["identifier"], choice["digest"])), None)
                if choice and installed is None:
                    st.error("The configured model identifier and digest are not both present in the local inventory. No substitute is selected.")
                if installed is not None:
                    try:
                        executor = _controlled_ollama_executor(record, installed, endpoint)
                    except LifecycleError as exc:
                        st.error(f"Frozen economic assumptions do not authorize this execution: {exc}")
                        executor = None
                st.caption("Live inference is restricted to the exact model digest recorded for this development fixture; runtime-effective context and seed remain unconfirmed unless the provider reports them.")
        elif not is_dev:
            st.info("Formal execution requires the exact model identity and digest in the frozen configuration to be present in the administrator-configured local Ollama inventory. No substitute or mock provider is available.")
        else:
            st.info("For this development run, enable SWE_EVALUATION_MOCK_PROVIDER=1 at local startup to use the isolated mock provider.")
        if executor is not None:
            label = "Run configured replacement attempt" if attempts else "Run assigned agent attempt"
            if st.button(label, key=f"evaluation-run-agent-{record.run_id}-{view.case_id}", type="primary", disabled=bool(not actor or (bool(attempts) and recovery_reason is None))):
                try:
                    _pause_controlled_evaluation_timer(st)
                    runner.run_agent_attempt(record.run_id, executor, actor=actor, current_configuration_sha256=config_hash, recovery_reason=recovery_reason)
                    st.session_state.pop(f"evaluation-mock-timeout-{record.run_id}-{view.case_id}", None)
                    st.rerun()
                except (ValueError, LifecycleError) as exc:
                    st.error(f"Model attempt was blocked: {exc}")
        if attempts and all(item.get("status") != "completed" for item in attempts):
            timing = _evaluation_review_timer(st, coordinator, store.load(record.run_id), actor or "evaluation workbench")
            if timing:
                _render_source(st, view.invoice)
                _render_business_rules(st)
            reason = st.text_input("Technical-failure closure reason", key=f"evaluation-tech-reason-{record.run_id}-{view.case_id}")
            if timing and st.button("Close invoice as technical failure", key=f"evaluation-close-tech-{record.run_id}-{view.case_id}", disabled=not (actor and reason.strip())):
                try:
                    runner.close_technical_failure(record.run_id, actor=actor, current_configuration_sha256=config_hash, active_human_effort_ms=timing[0], elapsed_ms=timing[1], reason=reason, active_effort_completeness=timing[2])
                    st.session_state.pop(f"controlled-review-timer:{record.run_id}:{view.case_id}", None)
                    st.session_state.pop("controlled-evaluation-active-timer-key", None)
                    st.rerun()
                except (ValueError, LifecycleError) as exc:
                    st.error(f"Technical-failure closure was blocked: {exc}")
        return

    st.markdown("#### Provisional model output · human disposition required")
    candidate = record.active_case.get("agent_candidate", {})
    latest_attempt = attempts[-1] if attempts else None
    initial_validation = validation_report_from_dict(candidate.get("initial_validation"))
    initial_grounding = grounding_report_from_dict(candidate.get("initial_grounding"))
    assessment = assess_initial_behavior(
        view.invoice, view.provisional_output, initial_grounding, initial_validation,
        attempt_id=latest_attempt.get("attempt_id") if latest_attempt else None,
        model_identity=latest_attempt.get("model_name") if latest_attempt else None,
    )
    _render_recommendation(st, view.provisional_output, latest_attempt)
    _render_behavioral_assessment(st, assessment)
    with st.expander("Initial model output checks", expanded=True):
        _render_grounding(st, initial_grounding, title="Source grounding of initial model output")
        _render_deterministic_validation(st, initial_validation, title="Deterministic verification of initial model output")
    with st.expander("Technical evidence · original execution events", expanded=False):
        st.json({"events": candidate.get("events", ()), "initial_validation": candidate.get("initial_validation"), "initial_grounding": candidate.get("initial_grounding")})
    timing = _evaluation_review_timer(st, coordinator, store.load(record.run_id), actor or "evaluation workbench")
    if timing is None:
        return
    _render_source(st, view.invoice)
    _render_business_rules(st)
    reviewed, action = _output_editor(st, view.invoice, "agent-assisted", initial=view.provisional_output, key_prefix=f"evaluation-{record.run_id}-{view.case_id}-agent-review")
    if reviewed is not None:
        try:
            runner.submit_agent_review(record.run_id, reviewed, actor=actor, current_configuration_sha256=config_hash, active_human_effort_ms=timing[0], review_elapsed_ms=timing[1], active_effort_completeness=timing[2])
            st.session_state.pop(f"controlled-review-timer:{record.run_id}:{view.case_id}", None)
            st.session_state.pop("controlled-evaluation-active-timer-key", None)
            st.success(f"Locked human-reviewed {action} for assigned case {view.case_id}.")
            st.rerun()
        except (ValueError, LifecycleError) as exc:
            st.error(f"Human-reviewed submission was blocked: {exc}")


def _workflow_failure_message(output: WorkflowOutput) -> str:
    return WORKFLOW_FAILURE_LABELS.get(output.failure_type, "The model could not produce a usable structured output.")


def _review_status(timer: Mapping[str, Any], intervals: list[Mapping[str, Any]], timer_key: str) -> str:
    """Describe the current review timer, including an interval restored from storage."""
    if timer.get("started") is not None:
        if timer.get("paused"):
            return "Interrupted" if timer.get("elapsed_incomplete") else "Paused"
        return "In progress"
    persisted = next((item for item in reversed(intervals) if item.get("interval_id") == timer_key), None)
    if persisted:
        if persisted.get("status") == "interrupted" or persisted.get("elapsed_completeness") == "unavailable":
            return "Interrupted"
        if persisted.get("status") == "paused":
            return "Paused"
        if persisted.get("status") == "active":
            return "Interrupted"
    return "Not started"


def _reason_label(value: str | None) -> str:
    return "Select a reason" if value is None else REASON_LABELS.get(value, value.replace("_", " ").title())


def _humanize_signal(value: str) -> str:
    return _reason_label(value) if value in REASON_LABELS else value.replace("_", " ").capitalize()


def _st():
    try:
        import streamlit as st
    except ImportError as exc:
        raise RuntimeError("Install the workbench extra with `pip install -e '.[workbench]'`.") from exc
    return st


def _public_mode() -> bool:
    return os.environ.get("SWE_PUBLIC_MODE", "0").lower() in {"1", "true", "yes"}


def _demonstration_only() -> bool:
    return os.environ.get("SWE_DEMONSTRATION_ONLY", "0").lower() in {"1", "true", "yes"}


def _ollama_endpoint() -> str:
    return os.environ.get("SWE_OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")


def _readiness(st, endpoint: str):
    cache = st.session_state.get("ollama-readiness-cache")
    if cache and cache[0] == endpoint and time.monotonic() - cache[1] < 20:
        return cache[2]
    result = check_ollama_readiness(endpoint)
    st.session_state["ollama-readiness-cache"] = (endpoint, time.monotonic(), result)
    return result


def _model_inventory(st, endpoint: str):
    cache = st.session_state.get("ollama-model-inventory-cache")
    if cache and cache[0] == endpoint and time.monotonic() - cache[1] < 20:
        return cache[2]
    models = tuple(list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=30)))
    st.session_state["ollama-model-inventory-cache"] = (endpoint, time.monotonic(), models)
    return models


def _practice_agent_executor(provider, model, settings: Mapping[str, Any], assumptions, profile, costing_basis: str) -> OllamaAgentExecutor:
    """Build Practice inference with the persisted requested runtime options."""
    return OllamaAgentExecutor(
        provider, model.model_name, model_identity=model, cost_assumptions=assumptions,
        cost_profile=profile, timeout_seconds=int(settings.get("ollama_timeout_seconds", 180)),
        inference_cost_basis=costing_basis, context_window=settings.get("ollama_context_window"),
        seed=settings.get("ollama_seed"),
    )


def _controlled_ollama_executor(record, installed_model, endpoint: str) -> OllamaAgentExecutor:
    """Build a controlled executor from frozen model, runtime, and cost inputs."""
    requested = (record.frozen_configuration or {}).get("requested_inference_settings", {})
    identity = ModelIdentity(
        "ollama", installed_model.name, digest=installed_model.digest,
        parameter_size=installed_model.parameter_size, quantization=installed_model.quantization,
    )
    costing_basis, compute_assumptions, cost_profile = frozen_executor_costing(record, identity)
    timeout = int(requested.get("timeout_seconds", 180))
    return OllamaAgentExecutor(
        OllamaProvider(OllamaClient(base_url=endpoint, timeout_seconds=timeout)), installed_model.name,
        model_identity=identity, timeout_seconds=timeout, cost_assumptions=compute_assumptions,
        cost_profile=cost_profile, inference_cost_basis=costing_basis,
        context_window=requested.get("context_window"), seed=requested.get("seed"),
    )


def _model_mutation_block(st, endpoint: str, readiness=None, *, inventory_available: bool = True) -> str | None:
    if _public_mode() or _demonstration_only():
        return "Model installation and removal are disabled in public or demonstration-only deployments."
    if not endpoint_is_local(endpoint):
        return "Model installation and removal require a loopback-configured Ollama endpoint."
    if readiness is None:
        try:
            readiness = _readiness(st, endpoint)
        except Exception as exc:
            return f"Ollama readiness could not be established: {exc}"
    if readiness is None or not isinstance(getattr(readiness, "status", None), str):
        return "Ollama readiness returned no usable state; model changes are disabled until refresh succeeds."
    if readiness.status not in {"available", "available_no_models"}:
        return f"Model changes are unavailable while Ollama status is {readiness.status.replace('_', ' ')}. Refresh readiness after resolving the service or inventory issue."
    if not inventory_available:
        return "Model changes are disabled because the installed-model inventory could not be verified. Refresh inventory before continuing."
    if ollama_operations.busy(endpoint):
        return "A model operation or inference request is active for this Ollama endpoint."
    if any(str(key).startswith("execution-active-") and value for key, value in st.session_state.items()):
        return "Model management is paused while an inference request is active."
    active_key = st.session_state.get("active_timer_key")
    active_timer = st.session_state.get(active_key, {}) if active_key else {}
    if active_timer.get("started") is not None:
        return "Finish or close the current measured review interval before changing installed models."
    if not _public_mode():
        try:
            for path in _store().root.glob("*.json"):
                try:
                    saved = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                completed = set(saved.get("completed", {}))
                for case_id, intervals in saved.get("review_intervals", {}).items():
                    if case_id in completed:
                        continue
                    if any(interval.get("status") in {"active", "paused", "interrupted"} for interval in intervals if isinstance(interval, dict)):
                        return f"Session {saved.get('session_id', path.stem)} has unfinished review timing for {case_id}. Resume or complete that case before changing installed models."
        except OSError:
            return "Persistent review status could not be checked; model changes are disabled until storage is available."
    return None


def _reset_scoped_confirmation(state: Any, key: str, target: str | None) -> bool:
    """Tie a persisted checkbox value to one exact selected model identifier."""
    target_key = f"{key}-target"
    if state.get(target_key) != target or state.pop(f"{key}-revoke", False):
        state[key] = False
        state[target_key] = target
    return bool(state.get(key, False))


def _available_catalog_models(catalog, installed_identifiers: set[str]):
    return tuple(item for item in catalog if item.identifier not in installed_identifiers)


def _model_pricing_status(st, identifier: str) -> str:
    settings = st.session_state.get("research_settings", {})
    basis = settings.get("inference_cost_basis", "unknown")
    if basis == "local_compute_allocation":
        return "Token pricing is not selected; local compute allocation applies to new practice sessions."
    if basis != "illustrative_token_pricing":
        return "Unknown or not selected for new practice sessions."
    if settings.get("custom_pricing_model") == identifier:
        if settings.get("custom_pricing_input") and settings.get("custom_pricing_output"):
            return "Custom illustrative token rates configured for new practice sessions."
        return "Custom model selected, but its illustrative rates are incomplete."
    if illustrative_profile(ModelIdentity(provider="ollama", model_name=identifier)) is not None:
        return "A built-in illustrative token profile is available for new practice sessions."
    return "Illustrative token pricing is selected, but no matching rate profile is configured."


def _store() -> WorkbenchStore:
    return WorkbenchStore(os.environ.get("SWE_WORKBENCH_DIR", str(Path.home() / ".synthetic-work-economics-lab" / "workbench")))


def _money_text(value: Any) -> str:
    return "" if value is None else str(value)


def _format_money(value: Any, currency: str | None) -> str:
    return "Unavailable" if value is None else format_currency(value, currency, include_currency_code=True)


def _dataframe(st, data, **kwargs):
    """Use Streamlit's current width API with compatibility for older installs."""
    parameters = inspect.signature(st.dataframe).parameters
    if "width" in parameters:
        kwargs["width"] = "stretch"
    else:
        kwargs["width"] = "stretch"
    return st.dataframe(data, **kwargs)


def _field_value(output: WorkflowOutput | None, name: str, fallback: Any = "") -> Any:
    if output is None:
        return fallback
    state = output.fields.get(name)
    if state is None:
        return fallback
    return state.reviewer_modified if state.reviewer_modified_set else state.validated if state.validated is not None else state.extracted if state.extracted is not None else fallback


def _completed_field_text(output: WorkflowOutput, name: str) -> str:
    state = output.fields.get(name)
    if state is not None and state.reviewer_modified_set and state.reviewer_modified is None:
        return "Explicitly cleared by reviewer"
    value = _field_value(output, name, None)
    return "Not provided" if value is None or value == "" else str(value)


def _state(classification: FieldClassification, value: Any, *, unresolved: str | None = None, waived: str | None = None) -> FieldState:
    if waived:
        return FieldState(classification, applicability=Applicability.WAIVED, reason=waived)
    normalized = None if value is None or value == "" else value
    return FieldState(classification, extracted=normalized, validated=normalized, unresolved=unresolved)


def _output_editor(st, invoice, workflow_id: str, *, initial: WorkflowOutput | None = None, key_prefix: str, attention_fields: set[str] | None = None) -> tuple[WorkflowOutput | None, str | None]:
    """Render staged review controls; disposition is available after a check."""
    st.markdown("#### Review and disposition")
    selected_fields: set[str] | None = None
    if initial is not None:
        field_names = list(dict.fromkeys([*initial.fields, *(name for name in FIELD_REGISTRY if not name.startswith("line_items.")), *(
            f"line_items[{index}].{name}"
            for index in range(len(invoice.line_items))
            for name in ("description", "quantity", "unit_price", "amount", "item_id", "ordered_quantity", "shipment_quantity", "ambiguous")
        )]))
        def review_field_label(name: str) -> str:
            labels = {"supplier.name": "Supplier name", "invoice_id": "Invoice identifier", "invoice_date": "Invoice date", "due_date": "Due date", "line_items": "Line item count", "subtotal": "Subtotal", "tax": "Tax", "total": "Invoice total", "currency": "Currency", "purchase_order_id": "Purchase order", "supporting_documents": "Supporting documents"}
            if name in labels:
                return labels[name]
            if name.startswith("line_items[") and "]." in name:
                index, field = name[len("line_items["):].split("].", 1)
                return f"Line {int(index) + 1} · {field.replace('_', ' ').title()}"
            return name.replace("_", " ").title()
        selected = st.multiselect(
            "Fields to correct or complete (optional)", field_names,
            default=[name for name in field_names if name in (attention_fields or set())],
            format_func=review_field_label,
            key=f"{key_prefix}-fields-to-correct",
            help="Unselected values remain exactly as extracted. Open the complete record below to inspect all fields.",
        ) if hasattr(st, "multiselect") else field_names
        selected_fields = set(selected)
        read_only_rows = [{"Extracted field": review_field_label(name), "Current value": str(_field_value(initial, name, "Not provided"))} for name in field_names]
        with st.expander("Complete extracted record", expanded=False):
            _dataframe(st, read_only_rows, hide_index=True)
    def input_value(label: str, field_name: str, default: Any, key: str) -> str:
        value = "" if default is None else str(default)
        if selected_fields is not None and field_name not in selected_fields:
            return value
        return st.text_input(label, value=value, key=key)

    st.caption("Enter values supported by the source." if initial is None else "Only selected fields are editable. All other extracted values pass through unchanged to fresh deterministic verification.")
    st.warning("Unsubmitted edits are held only in this browser session and may be lost after a refresh or interruption. Saved timing checkpoints do not preserve field drafts.")
    supplier = input_value("Supplier name", "supplier.name", _field_value(initial, "supplier.name", ""), f"{key_prefix}-supplier")
    invoice_id = input_value("Invoice identifier", "invoice_id", _field_value(initial, "invoice_id", ""), f"{key_prefix}-id")
    invoice_date = input_value("Invoice date (YYYY-MM-DD)", "invoice_date", _field_value(initial, "invoice_date", ""), f"{key_prefix}-date")
    due_date = input_value("Due date (YYYY-MM-DD, if present)", "due_date", _field_value(initial, "due_date", ""), f"{key_prefix}-due-date")
    currency = input_value("Currency", "currency", _field_value(initial, "currency", ""), f"{key_prefix}-currency")
    st.markdown("#### Line items")
    line_values: list[dict[str, Any]] = []
    initial_line_indexes = [int(name.split("[")[1].split("]")[0]) for name in (initial.fields if initial else {}) if name.startswith("line_items[")]
    line_count = max(len(invoice.line_items), max(initial_line_indexes, default=-1) + 1)
    for index in range(line_count):
        defaults = {"description": _field_value(initial, f"line_items[{index}].description", ""), "quantity": _field_value(initial, f"line_items[{index}].quantity", ""), "unit_price": _field_value(initial, f"line_items[{index}].unit_price", ""), "amount": _field_value(initial, f"line_items[{index}].amount", ""), "item_id": _field_value(initial, f"line_items[{index}].item_id", ""), "ordered_quantity": _field_value(initial, f"line_items[{index}].ordered_quantity", ""), "shipment_quantity": _field_value(initial, f"line_items[{index}].shipment_quantity", ""), "ambiguous": bool(_field_value(initial, f"line_items[{index}].ambiguous", invoice.line_items[index].ambiguous if index < len(invoice.line_items) else False))}
        remove = bool(st.checkbox(f"Remove line item {index + 1}", value=False, key=f"{key_prefix}-remove-{index}")) if index >= len(invoice.line_items) else False
        if remove:
            continue
        st.markdown(f"##### Line item {index + 1}")
        identity_cols = st.columns([3, 1.2])
        with identity_cols[0]: description = input_value("Description", f"line_items[{index}].description", _money_text(defaults["description"]), f"{key_prefix}-desc-{index}")
        with identity_cols[1]: item_id = input_value("Item ID", f"line_items[{index}].item_id", _money_text(defaults["item_id"]), f"{key_prefix}-item-{index}")
        value_cols = st.columns([1, 1, 1, 1])
        with value_cols[0]: quantity = input_value("Quantity", f"line_items[{index}].quantity", _money_text(defaults["quantity"]), f"{key_prefix}-qty-{index}")
        with value_cols[1]: unit_price = input_value("Unit price", f"line_items[{index}].unit_price", _money_text(defaults["unit_price"]), f"{key_prefix}-price-{index}")
        with value_cols[2]: amount = input_value("Line amount", f"line_items[{index}].amount", _money_text(defaults["amount"]), f"{key_prefix}-amount-{index}")
        with value_cols[3]: ordered_quantity = input_value("Ordered quantity", f"line_items[{index}].ordered_quantity", _money_text(defaults["ordered_quantity"]), f"{key_prefix}-ordered-{index}")
        shipment_quantity = input_value("Shipped quantity", f"line_items[{index}].shipment_quantity", _money_text(defaults["shipment_quantity"]), f"{key_prefix}-shipped-{index}")
        checkbox = getattr(st, "checkbox", None)
        ambiguity_field = f"line_items[{index}].ambiguous"
        ambiguous = checkbox("Line item is ambiguous in the source", value=defaults["ambiguous"], key=f"{key_prefix}-ambiguous-{index}") if checkbox is not None and (selected_fields is None or ambiguity_field in selected_fields) else defaults["ambiguous"]
        line_values.append({"description": description, "item_id": item_id, "quantity": quantity, "unit_price": unit_price, "amount": amount, "ordered_quantity": ordered_quantity, "shipment_quantity": shipment_quantity, "ambiguous": ambiguous})
    subtotal = input_value("Subtotal", "subtotal", _money_text(_field_value(initial, "subtotal", "")), f"{key_prefix}-subtotal")
    tax = input_value("Tax", "tax", _money_text(_field_value(initial, "tax", "")), f"{key_prefix}-tax")
    total = input_value("Invoice total", "total", _money_text(_field_value(initial, "total", "")), f"{key_prefix}-total")
    po = input_value("Purchase order (if applicable)", "purchase_order_id", _money_text(_field_value(initial, "purchase_order_id", "")), f"{key_prefix}-po")
    document_value = _field_value(initial, "supporting_documents", [])
    structured_documents: list[dict[str, Any]] = []
    if isinstance(document_value, (list, tuple)) and document_value:
        if selected_fields is None or "supporting_documents" in selected_fields:
            st.markdown("#### Supporting documents")
        for doc_index, original_doc in enumerate(document_value):
            doc = dict(original_doc) if isinstance(original_doc, dict) else {"details": original_doc}
            if selected_fields is None or "supporting_documents" in selected_fields:
                st.caption(f"Document {doc_index + 1}")
                doc_type = st.text_input("Document type", value=str(doc.get("type", "")), key=f"{key_prefix}-doc-type-{doc_index}")
                line_items = doc.get("line_items") if isinstance(doc.get("line_items"), list) else []
                first_line = dict(line_items[0]) if line_items and isinstance(line_items[0], dict) else {}
                item_id_value = st.text_input("Document item ID", value=str(first_line.get("item_id", doc.get("item_id", ""))), key=f"{key_prefix}-doc-item-{doc_index}")
                shipped_value = st.text_input("Document shipped quantity", value=str(first_line.get("shipment_quantity", doc.get("shipment_quantity", ""))), key=f"{key_prefix}-doc-shipped-{doc_index}")
                doc["type"] = doc_type
                if line_items:
                    first_line["item_id"] = item_id_value
                    if shipped_value.strip(): first_line["shipment_quantity"] = shipped_value
                    doc["line_items"] = [first_line, *line_items[1:]]
                else:
                    doc["item_id"] = item_id_value
                    if shipped_value.strip(): doc["shipment_quantity"] = shipped_value
            structured_documents.append(doc)
    else:
        add_document = False
        checkbox = getattr(st, "checkbox", None)
        if checkbox is not None and (selected_fields is None or "supporting_documents" in selected_fields):
            add_document = checkbox("Add supporting-document evidence", value=False, key=f"{key_prefix}-add-document")
        if add_document:
            st.markdown("#### Supporting document")
            doc_type = st.text_input("Document type", value="partial_shipment", key=f"{key_prefix}-doc-type-new")
            item_id_value = st.text_input("Document item ID", value="", key=f"{key_prefix}-doc-item-new")
            shipped_value = st.text_input("Document shipped quantity", value="", key=f"{key_prefix}-doc-shipped-new")
            structured_documents.append({"type": doc_type, "line_items": [{"item_id": item_id_value, "shipment_quantity": shipped_value}]})
        else:
            st.caption("No supporting documents supplied. Add them only when the invoice provides evidence requiring review.")
    document_details = json.dumps(structured_documents, ensure_ascii=False)
    try:
        total_decimal = Decimal(total) if total.strip() else None
    except InvalidOperation:
        total_decimal = None
    po_value = po.strip() or None
    try:
        parsed_documents = json.loads(document_details) if document_details.strip() else []
        document_unresolved = None
    except (json.JSONDecodeError, TypeError):
        parsed_documents = []
        document_unresolved = "supporting documents must be valid JSON"
    fields: dict[str, FieldState] = {
        "supplier.name": _state(FieldClassification.REQUIRED, supplier, unresolved="not entered by reviewer" if not supplier.strip() else None),
        "invoice_id": _state(FieldClassification.REQUIRED, invoice_id, unresolved="not entered by reviewer" if not invoice_id.strip() else None),
        "invoice_date": _state(FieldClassification.REQUIRED, invoice_date, unresolved="not entered by reviewer" if not invoice_date.strip() else None),
        "due_date": _state(FieldClassification.CONDITIONALLY_REQUIRED, due_date, unresolved="not entered by reviewer" if not due_date.strip() else None),
        "line_items": _state(FieldClassification.REQUIRED, len(line_values), unresolved="no line items entered by reviewer" if not line_values else None),
        "subtotal": _state(FieldClassification.REQUIRED, subtotal, unresolved="not entered by reviewer" if not subtotal.strip() else None),
        "tax": _state(FieldClassification.REQUIRED, tax, unresolved="not entered by reviewer" if not tax.strip() else None),
        "total": _state(FieldClassification.REQUIRED, total, unresolved="not entered by reviewer" if not total.strip() else None),
        "currency": _state(FieldClassification.REQUIRED, currency, unresolved="not entered by reviewer" if not currency.strip() else None),
        "purchase_order_id": _state(
            FieldClassification.CONDITIONALLY_REQUIRED, po_value,
            unresolved="not entered by reviewer" if (total_decimal is None or total_decimal >= Decimal("1000.00")) and po_value is None else None,
        ),
        "supporting_documents": _state(FieldClassification.CONDITIONALLY_REQUIRED, parsed_documents, unresolved=document_unresolved or ("not entered by reviewer" if not document_details.strip() else None), waived="no supporting-document rule triggered" if not document_details.strip() and initial is not None else None),
    }
    for index, row in enumerate(line_values):
        for name, value in row.items():
            unresolved = "not entered by reviewer" if isinstance(value, str) and not value.strip() and name != "item_id" else None
            fields[f"line_items[{index}].{name}"] = _state(FIELD_REGISTRY[f"line_items.{name}"].classification, value, unresolved=unresolved)
    preview_key = f"{key_prefix}-verification-preview"
    signature = hashlib.sha256(json.dumps(contract_to_dict(fields), sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    preview_requested = st.button("Check entered values", key=f"{key_prefix}-preview")
    preview_validation = None
    if preview_requested:
        st.session_state[preview_key] = signature
    if st.session_state.get(preview_key) == signature:
        # Decision is not part of verification. This transient candidate is never
        # persisted or displayed as a reviewer-selected disposition.
        preview_candidate = WorkflowOutput(invoice.case_id, workflow_id, fields, (), (), Decision.ACCEPT, None, (), {}, "completed")
        preview_validation, _ = validate_workflow_output(invoice, preview_candidate)
        _render_grounding(st, ground_workflow_output(invoice, preview_candidate), title="Source grounding preview")
        _render_deterministic_validation(st, preview_validation, title="Deterministic verification preview")
    else:
        st.info("Enter the values you can support from the source, then check them to review verification findings.")
        return None, None

    notes_editor = getattr(st, "text_area", st.text_input)
    reviewer_notes = notes_editor("Reviewer notes (optional)", value="", key=f"{key_prefix}-reviewer-notes")
    st.markdown("#### Final disposition")
    disposition = st.radio("Disposition", [Decision.ACCEPT.value, Decision.ESCALATE.value], index=None, key=f"{key_prefix}-disposition", horizontal=True)
    if disposition is None:
        st.caption("No disposition is selected. Choose Accept or Escalate before submitting.")
    else:
        st.caption(f"Selected disposition: {disposition}. You can change it before submitting.")
    action = Decision(disposition) if disposition else None
    reason = None
    secondary_reasons: tuple[EscalationReason, ...] = ()
    if action == Decision.ESCALATE:
        reason_values = [None] + [reason.value for reason in EscalationReason]
        reason = st.selectbox("Primary escalation reason", reason_values, index=0, format_func=_reason_label, key=f"{key_prefix}-reason", help="Choose the single reason that best explains why the invoice cannot be accepted.")
        if reason:
            st.caption(REASON_HELP.get(reason, "Select the applicable controlled reason."))
        secondary_values = [value for value in reason_values if value is not None and value != reason]
        multiselect = getattr(st, "multiselect", None)
        selected_secondary = multiselect("Additional escalation reasons (optional)", secondary_values, default=[], format_func=_reason_label, key=f"{key_prefix}-secondary-reasons") if multiselect is not None else []
        secondary_reasons = tuple(EscalationReason(value) for value in dict.fromkeys(selected_secondary) if value and value != reason)
    submitted = st.button("Submit disposition", key=f"{key_prefix}-submit", type="primary")
    if action is None:
        if submitted:
            st.error("Select Accept or Escalate before submitting.")
        return None, None
    if action == Decision.ESCALATE and reason is None:
        if submitted:
            st.error("Select a primary escalation reason before submitting.")
        return None, None
    if action == Decision.ACCEPT and preview_validation is not None and preview_validation.deterministic_unsafe_to_accept:
        if submitted:
            st.error("Accept is blocked while deterministic checks show an unresolved mandatory failure. Correct the affected field or choose Escalate.")
        return None, None
    reviewer_identified_fields: list[str] = []
    if initial is not None:
        identify = getattr(st, "multiselect", None)
        if identify is not None:
            reviewer_identified_fields = identify(
                "Fields I identified for correction or follow-up",
                list(fields), default=[], key=f"{key_prefix}-identified-fields",
                help="This records your own assessment. It does not reveal the reference answer or count as a successful correction by itself.",
            )
    validation_results = tuple(initial.validation_results) if initial is not None else ()
    discrepancy_indicators = tuple(initial.discrepancy_indicators) if initial is not None else ()
    if reason and reason not in discrepancy_indicators:
        discrepancy_indicators = (*discrepancy_indicators, reason)
    evidence = {"reviewer_notes": reviewer_notes} if reviewer_notes.strip() else {}
    if initial is not None:
        evidence["reviewer_identified_fields"] = list(dict.fromkeys(reviewer_identified_fields))
    candidate = WorkflowOutput(invoice.case_id, workflow_id, fields, validation_results, discrepancy_indicators, action, EscalationReason(reason) if reason else None, secondary_reasons, evidence, "completed")
    if not submitted:
        return None, None
    return candidate, action.value


def _render_source(st, invoice) -> None:
    st.subheader("Source invoice")
    _dataframe(st, [{"Invoice field": label, "Source value": value or "Not provided"} for label, value in (("Supplier", invoice.supplier.get("name")), ("Invoice identifier", invoice.invoice_id), ("Invoice date", invoice.invoice_date), ("Due date", invoice.due_date))], hide_index=True)
    st.caption(f"Amounts in {invoice.currency or 'currency not provided'} · Source values are shown as supplied.")
    meta = st.columns(3)
    meta[0].metric("Subtotal", _format_money(invoice.subtotal, invoice.currency))
    meta[1].metric("Tax", _format_money(invoice.tax, invoice.currency))
    meta[2].metric("Invoice total", _format_money(invoice.total, invoice.currency))
    rows = [{"Description": line.description or "Not provided", "Item ID": line.item_id or "Not provided", "Quantity": line.quantity if line.quantity is not None else "Not provided", "Ordered quantity": line.ordered_quantity if line.ordered_quantity is not None else "Not provided", "Shipped quantity": line.shipment_quantity if line.shipment_quantity is not None else "Not provided", "Unit price": _format_money(line.unit_price, invoice.currency), "Line amount": _format_money(line.amount, invoice.currency)} for line in invoice.line_items]
    _dataframe(st, rows, hide_index=True)
    st.write(f"Purchase order: {invoice.purchase_order_id if invoice.purchase_order_id else 'Not provided'}")
    if invoice.total is not None and invoice.total < PO_THRESHOLD:
        st.write(f"Purchase-order requirement: Not required under the controlled ${PO_THRESHOLD:,.2f} threshold.")
    elif invoice.total is None:
        st.write(f"Purchase-order requirement: Applicability unknown because the invoice total is not provided; threshold is ${PO_THRESHOLD:,.2f}.")
    elif invoice.purchase_order_id:
        st.write(f"Purchase-order requirement: Required under the controlled ${PO_THRESHOLD:,.2f} threshold; source identifier is present.")
    else:
        st.write(f"Purchase-order requirement: Required under the controlled ${PO_THRESHOLD:,.2f} threshold; source identifier is not provided.")
    with st.expander("Supporting documents"):
        if invoice.supporting_documents:
            for index, document in enumerate(invoice.supporting_documents, start=1):
                st.markdown(f"**Document {index}: {document.get('type', 'Supporting document')}**")
                st.write(f"Identifier: {document.get('document_id', document.get('id', 'Unavailable'))}")
                for item in document.get("line_items", []):
                    st.write(f"Item {item.get('item_id', item.get('description', 'Not identified'))} · ordered quantity: {item.get('ordered_quantity', 'Not provided')} · shipped quantity: {item.get('shipment_quantity', 'Not provided')} · invoiced quantity: {item.get('invoiced_quantity', 'Not provided')}")
        else:
            partial_shipment = any(line.shipment_quantity is not None for line in invoice.line_items)
            st.write("Supporting documents: required shipment evidence is not supplied in the source." if partial_shipment else "Supporting documents: not applicable to a partial shipment; none are supplied in the source.")
    with st.expander("Technical source details"):
        st.json(contract_to_dict(invoice))


def _record_run(st, invoice, run, mode: str, *, initial_output: WorkflowOutput | None = None, terminal_status: str | None = None, behavioral_assessment=None) -> None:
    nonce = st.session_state.get("practice_session_nonce", "default") if mode == "practice" else mode
    session_key = f"{mode}:{nonce}:{run.workflow_id}"
    session = _session_for(st, mode, session_key)
    candidate_session = deepcopy(session)
    if not candidate_session.settings:
        candidate_session.settings.update(st.session_state.get("research_settings", {}))
    payload = {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(run.output), "events": [contract_to_dict(event) for event in run.events]}
    payload["execution_records"] = [contract_to_dict(record) for record in run.execution_records]
    attempt_history = candidate_session.execution_attempts.get(invoice.case_id, [])
    payload["attempt_count"] = len(attempt_history)
    payload["attempt_summaries"] = [{
        "attempt_id": item.get("attempt_id"), "attempt_sequence": item.get("attempt_sequence"),
        "model_name": item.get("model_name"), "status": item.get("status"),
        "failure_reason": item.get("failure_reason"), "recovery_reason": item.get("recovery_reason"),
        "inference_cost": (item.get("payload") or {}).get("inference_cost"),
        "provider_duration_ms": next((record.get("total_duration_ms") for record in (item.get("payload") or {}).get("execution_records", []) if record.get("total_duration_ms") is not None), None),
        "recommendation": ((item.get("payload") or {}).get("output") or {}).get("decision", "Unavailable"),
        "deterministic_findings": [check.get("name") for check in ((item.get("payload") or {}).get("initial_validation") or {}).get("checks", []) if check.get("status") in {"failed", "unable_to_verify"}],
        "behavioral_assessment": (item.get("payload") or {}).get("behavioral_assessment"),
    } for item in attempt_history]
    if run.initial_validation is not None:
        payload["initial_validation"] = contract_to_dict(run.initial_validation)
    if run.final_validation is not None:
        payload["final_validation"] = contract_to_dict(run.final_validation)
    if run.initial_grounding is not None:
        payload["initial_grounding"] = contract_to_dict(run.initial_grounding)
    if run.final_grounding is not None:
        payload["final_grounding"] = contract_to_dict(run.final_grounding)
    if terminal_status is not None:
        payload["terminal_status"] = terminal_status
    if initial_output is not None:
        payload["initial_output"] = contract_to_dict(initial_output); payload["reviewed_output"] = contract_to_dict(run.output)
    if behavioral_assessment is None:
        attempts = candidate_session.execution_attempts.get(invoice.case_id, [])
        if attempts:
            behavioral_assessment = assessment_from_dict((attempts[-1].get("payload") or {}).get("behavioral_assessment"))
    if behavioral_assessment is not None:
        payload["behavioral_assessment"] = assessment_to_dict(behavioral_assessment)
    candidate_session.record_decision(DecisionRecord(invoice.case_id, run.workflow_id, run.output.decision.value, now_utc(), payload))
    if not _public_mode():
        _store().save(candidate_session)
    # Publish the in-memory mutation only after durable persistence succeeds.
    session.__dict__.clear()
    session.__dict__.update(candidate_session.__dict__)
    st.session_state[f"completed-{mode}-{nonce}-{run.workflow_id}-{invoice.case_id}"] = True
    if mode == "practice":
        next_case_id = candidate_session.next_case_id
        next_case_key = f"practice-next-case:{candidate_session.session_id}:{run.workflow_id}"
        if next_case_id is not None:
            st.session_state[next_case_key] = next_case_id
        else:
            st.session_state.pop(next_case_key, None)
    if (st.session_state.get("active_timer_key") or "").endswith(f"-{invoice.case_id}"):
        st.session_state["active_timer_key"] = None


def _practice_artifact_fingerprints() -> dict[str, str]:
    invoices = load_practice_invoices()
    references = load_practice_references()
    return {
        "practice_invoice_sha256": sha256_commitment({key: contract_to_dict(value) for key, value in sorted(invoices.items())}),
        "practice_reference_sha256": sha256_commitment({key: contract_to_dict(value) for key, value in sorted(references.items())}),
    }


def _session_for(st, mode: str, session_key: str):
    """Return the active session, restoring the latest open practice session after reload."""
    workflow_id = session_key.rsplit(":", 1)[-1]
    sessions = st.session_state.setdefault("workflow_sessions", {})
    if session_key in sessions:
        session = sessions[session_key]
        if getattr(session, "workflow_id", None) == workflow_id:
            return session
        # An in-memory legacy/ambiguous session must not cross workflow boundaries.
        del sessions[session_key]
    if not _public_mode():
        candidates = []
        for path in sorted(_store().root.glob("session-*.json")):
            try:
                candidate = _store().load(path.stem)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            if candidate.mode == mode and candidate.workflow_id == workflow_id and not candidate.locked:
                candidates.append(candidate)
        if candidates:
            session = max(candidates, key=lambda item: item.last_activity_at_utc or item.created_at_utc or "")
            sessions[session_key] = session
            return session
    session = new_session(mode, list(load_practice_invoices()), workflow_id=workflow_id)
    session.settings.update(st.session_state.get("research_settings", {}))
    session.settings.setdefault("ollama_base_url", os.environ.get("SWE_OLLAMA_BASE_URL", "http://localhost:11434"))
    session.settings.update(_practice_artifact_fingerprints())
    sessions[session_key] = session
    return session


def _session_nonce_from_timing(session, mode: str) -> str | None:
    for intervals in session.review_intervals.values():
        for interval in intervals:
            parts = str(interval.get("interval_id", "")).split("-")
            if len(parts) >= 5 and parts[0] == "timer" and parts[1] == mode:
                return parts[2]
    return None


def _practice_timer_key(st, session, mode: str, nonce: str, workflow_id: str, case_id: str) -> str | None:
    """Resolve the timer for the actual stage whose controls are rendered."""
    if case_id in session.completed:
        return None
    if mode == "demonstration":
        return f"timer-demonstration-{case_id}"
    if workflow_id == "manual":
        return f"timer-{mode}-{nonce}-manual-{case_id}"
    state_prefix = f"{mode}-{nonce}-{case_id}"
    history = session.execution_attempts.get(case_id, [])
    has_valid_output = any(item.get("status") == "completed" and not item.get("failure_reason") for item in history)
    result = st.session_state.get(f"agent-run-{state_prefix}-record")
    if not has_valid_output and result is not None and getattr(getattr(result, "output", None), "processing_status", None) == "failed":
        return f"timer-{mode}-{nonce}-agent-recovery-{case_id}"
    if history and history[-1].get("failure_reason") and not has_valid_output:
        return f"timer-{mode}-{nonce}-agent-recovery-{case_id}"
    return f"timer-{mode}-{nonce}-agent-review-{case_id}"


def _persistence_failure(st, exc: Exception, session_key: str) -> None:
    if not isinstance(exc, SessionConflictError):
        st.error(str(exc))
        return
    st.error(f"This session changed in another browser tab. Your unsaved action was not written. Reload the latest saved session before continuing. ({exc})")
    if not _public_mode() and st.button("Reload latest session", key=f"reload-session-{hashlib.sha256(session_key.encode()).hexdigest()[:12]}"):
        current = st.session_state.get("workflow_sessions", {}).get(session_key)
        if current is None:
            st.error("No in-memory session identity is available. Reopen Results and select the latest saved session.")
            return
        latest = _store().load(current.session_id)
        st.session_state.setdefault("workflow_sessions", {})[session_key] = latest
        st.session_state["active_timer_key"] = None
        st.rerun()


def _start_new_practice_session(st) -> str:
    """Create fresh workflow sessions and mark them as explicit user state."""
    if not _pause_timer_for_navigation(st):
        return ""
    nonce = uuid.uuid4().hex[:8]
    st.session_state["practice_session_nonce"] = nonce
    sessions = st.session_state.setdefault("workflow_sessions", {})
    settings = dict(st.session_state.get("research_settings", {}))
    settings.setdefault("ollama_base_url", os.environ.get("SWE_OLLAMA_BASE_URL", "http://localhost:11434"))
    settings.update(_practice_artifact_fingerprints())
    for workflow_id in ("manual", "agent-assisted"):
        session = new_session("practice", list(load_practice_invoices()), workflow_id=workflow_id)
        session.settings.update(settings)
        sessions[f"practice:{nonce}:{workflow_id}"] = session
    return nonce


def _end_active_operation(st, session_key: str, operation_id: str) -> None:
    session = st.session_state.get("workflow_sessions", {}).get(session_key)
    if session is None or operation_id not in session.active_operations:
        return
    candidate = deepcopy(session)
    candidate.end_operation(operation_id, now_utc())
    if not _public_mode():
        _store().save(candidate)
    session.__dict__.clear()
    session.__dict__.update(candidate.__dict__)


def _begin_active_operation(st, session_key: str, case_id: str, operation_id: str) -> None:
    session = st.session_state.get("workflow_sessions", {}).get(session_key)
    if session is None:
        raise ValueError("Practice session could not be found before inference.")
    candidate = deepcopy(session)
    candidate.begin_operation(operation_id, case_id, "inference", now_utc())
    if not _public_mode():
        _store().save(candidate)
    session.__dict__.clear()
    session.__dict__.update(candidate.__dict__)


def _persist_agent_attempt(st, invoice, result, *, mode: str, nonce: str, model_name: str, timeout_seconds: int, model_digest: str | None = None, cost_assumptions: Mapping[str, Any] | None = None, recovery_reason: str | None = None, operation_id: str | None = None) -> None:
    """Persist one completed or failed attempt before rendering any recovery action."""
    record = result.execution_records[-1] if result.execution_records else None
    attempt_id = getattr(record, "run_id", None) or f"attempt-{uuid.uuid4().hex[:12]}"
    marker = f"{mode}:{nonce}:{invoice.case_id}:{attempt_id}"
    if marker in st.session_state.setdefault("persisted-agent-attempts", set()):
        return
    session_key = f"{mode}:{nonce}:agent-assisted"
    session = _session_for(st, mode, session_key)
    if not session.settings:
        session.settings.update(st.session_state.get("research_settings", {}))
        session.settings.setdefault("ollama_base_url", os.environ.get("SWE_OLLAMA_BASE_URL", "http://localhost:11434"))
    prior = session.execution_attempts.get(invoice.case_id, [])
    runtime = getattr(record, "runtime_configuration", None) or {"timeout_seconds": timeout_seconds, "mode": "generate", "temperature": 0.0, "max_tokens": 1600}
    runtime = dict(runtime)
    runtime.setdefault("timeout_seconds", timeout_seconds)
    if cost_assumptions is not None and not runtime.get("configuration_sha256"):
        runtime["cost_assumptions"] = dict(cost_assumptions)
    attempt_cost = next((event.inference_cost for event in reversed(result.events) if event.inference_cost is not None), None)
    payload = {
        "source_invoice": contract_to_dict(invoice),
        "output": contract_to_dict(result.output),
        "events": [contract_to_dict(event) for event in result.events],
        "execution_records": [contract_to_dict(item) for item in result.execution_records],
        "inference_cost": str(attempt_cost) if attempt_cost is not None else None,
        "initial_validation": contract_to_dict(result.initial_validation) if result.initial_validation is not None else None,
        "final_validation": contract_to_dict(result.final_validation) if result.final_validation is not None else None,
        "initial_grounding": contract_to_dict(result.initial_grounding) if result.initial_grounding is not None else None,
        "final_grounding": contract_to_dict(result.final_grounding) if result.final_grounding is not None else None,
    }
    assessment = assess_initial_behavior(
        invoice, result.output, result.initial_grounding, result.initial_validation,
        attempt_id=attempt_id,
        model_identity=(getattr(record, "model_display_name", None) or model_name),
    )
    payload["behavioral_assessment"] = assessment_to_dict(assessment)
    attempt = ExecutionAttemptRecord(
        attempt_id=attempt_id,
        case_id=invoice.case_id,
        attempt_sequence=len(prior) + 1,
        model_name=getattr(record, "model_display_name", None) or model_name,
        model_digest=getattr(record, "model_version_or_digest", None) or model_digest,
        runtime_configuration=dict(runtime),
        status=getattr(record, "status", None) or result.output.processing_status,
        failure_reason=(result.output.failure_type or result.output.required_escalation_fields.get("provider_error")) if result.output.processing_status == "failed" else None,
        created_at_utc=now_utc(),
        payload=payload,
        recovery_reason=recovery_reason,
    )
    candidate_session = deepcopy(session)
    candidate_session.record_attempt(attempt)
    if operation_id is not None:
        candidate_session.end_operation(operation_id, now_utc())
    if not _public_mode():
        _store().save(candidate_session)
    session.__dict__.clear()
    session.__dict__.update(candidate_session.__dict__)
    st.session_state["persisted-agent-attempts"].add(marker)


def _agent_attempt_history(st, mode: str, nonce: str, case_id: str) -> list[dict[str, Any]]:
    session = _session_for(st, mode, f"{mode}:{nonce}:agent-assisted")
    return list(session.execution_attempts.get(case_id, []))


def _render_attempt_history(st, history: list[dict[str, Any]]) -> None:
    for item in history:
        payload_record = (item.get("payload") or {}).get("execution_records", [])
        first_record = payload_record[0] if payload_record else {}
        recovery_reason = item.get("recovery_reason")
        st.write(f"Attempt {item.get('attempt_sequence')}: **{item.get('model_name') or 'Unknown model'}** · status `{item.get('status', 'unknown')}` · failure `{item.get('failure_reason') or 'none'}` · recovery reason `{recovery_reason or 'initial attempt'} `")
        assessment = assessment_from_dict((item.get("payload") or {}).get("behavioral_assessment"))
        if assessment and assessment.findings:
            st.caption(f"Behavioral evidence: {len(assessment.findings)} candidate material finding(s); criteria {assessment.criteria_version}, {assessment.criteria_approval_status.replace('_', ' ')}.")
        st.caption(f"Attempt ID: `{item.get('attempt_id')}` · digest: `{item.get('model_digest') or 'Unknown'}` · input tokens: `{first_record.get('input_tokens', 'Unknown')}` · output tokens: `{first_record.get('output_tokens', 'Unknown')}` · client elapsed: `{first_record.get('client_elapsed_ms', 'Unknown')}` ms")
        if first_record.get("response_text") is not None:
            with st.expander(f"Raw response · attempt {item.get('attempt_sequence')}"):
                st.code(first_record["response_text"], language="json")


def _session_time(session) -> datetime | None:
    value = session.created_at_utc or session.last_activity_at_utc
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _session_label(session) -> str:
    timestamp = _session_time(session)
    when = timestamp.astimezone().strftime("%b %d, %Y · %I:%M %p") if timestamp else "Date unavailable"
    workflow_label = session.workflow_id.replace("-", " ").title() if session.workflow_id else "Workflow unavailable"
    models = sorted({execution.get("model_display_name") for record in session.completed.values() for execution in record.output.get("execution_records", []) if execution.get("model_display_name")})
    model_label = f" · {', '.join(models)}" if models else ""
    timestamp_label = " · inferred time" if session.timestamps_inferred else ""
    state_label = "Complete" if len(session.completed) == len(session.case_ids) else "In progress"
    short_id = session.session_id.rsplit("-", 1)[-1][:8]
    return f"{when} · {session.mode.title()} · {workflow_label}{model_label} · {len(session.completed)}/{len(session.case_ids)} · {state_label}{timestamp_label} · ID {short_id}"


def _render_business_rules(st) -> None:
    with st.expander("Business Rules reference", expanded=False):
        st.markdown("#### 1. Required invoice information")
        st.markdown("Supplier name, invoice identifier, invoice date, currency when monetary values are present, line-item description, invoiced quantity, unit price, amount, and payable totals must be extracted when present and unambiguous.")
        st.markdown("#### 2. Conditional information")
        st.markdown(f"Purchase order: required only when the invoice total is at or above the controlled synthetic {_format_money(PO_THRESHOLD, 'USD')} threshold. Due dates and item identifiers are recorded when supplied, but their absence alone is not an escalation. Ordered and shipped quantities, and supporting documents, apply when the invoice presents a partial-shipment or other evidence requirement.")
        st.markdown("#### 3. Arithmetic and financial reconciliation")
        st.markdown("Line quantities × unit prices, subtotal, tax, and total must reconcile with zero unexplained material variance. Cent rounding is permitted. A documented partial shipment may be accepted when the invoiced quantity and amount reconcile to the supporting evidence.")
        st.markdown("#### 4. Acceptance and escalation conditions")
        st.markdown("Only Accept and Escalate are final decisions. Accept requires complete, validated material information and no unresolved material conflict. Escalate when required information, documentation, arithmetic, ambiguity, mismatch, or a business rule conflict prevents dependable acceptance.")
        st.markdown("#### 5. Escalation reason precedence")
        for index, reason in enumerate(PRECEDENCE, start=1):
            st.markdown(f"{index}. {_reason_label(reason.value)}")
        with st.expander("Technical rule codes"):
            st.json({"required_fields": [name for name, spec in FIELD_REGISTRY.items() if spec.classification == FieldClassification.REQUIRED], "conditional_fields": [name for name, spec in FIELD_REGISTRY.items() if spec.classification == FieldClassification.CONDITIONALLY_REQUIRED], "precedence": [reason.value for reason in PRECEDENCE]})


def _render_recommendation(st, output: WorkflowOutput | None, record: Any = None) -> None:
    st.markdown("### Agent recommendation (provisional)")
    if output is None or output.processing_status != "completed":
        st.info("No provisional recommendation is available.")
        return
    st.caption("Output contract validation passed. This confirms structure only; it does not establish correctness or authorize acceptance. Human disposition is pending.")
    cards = st.columns(3)
    cards[0].metric("Proposed disposition", output.decision.value)
    cards[1].metric("Primary reason", _reason_label(output.primary_escalation_reason.value) if output.primary_escalation_reason else "None")
    provider_status = record.get("status") if isinstance(record, Mapping) else getattr(record, "status", None)
    cards[2].metric("Provider execution", provider_status or "Unavailable")
    st.write("Model-reported validation:", ", ".join(_humanize_signal(value) for value in output.validation_results) or "No findings reported")
    st.write("Model-reported discrepancy signals:", ", ".join(_reason_label(value) if value in REASON_LABELS else value.replace("_", " ").capitalize() for value in output.discrepancy_indicators) or "No discrepancy reported")
    unresolved = output.required_escalation_fields.get("unresolved_fields", {})
    readable_unresolved = [name.replace("_", " ").replace(".", " · ").title() for name in unresolved]
    st.write("Model-identified fields needing review:", ", ".join(readable_unresolved) if readable_unresolved else "None reported")
    with st.expander("Technical evidence · original model output"):
        st.json(contract_to_dict(output))


def _render_deterministic_validation(st, report, *, title: str = "Deterministic verification") -> None:
    if report is None:
        return
    with st.expander(title, expanded=True):
        rows = [{"Verification check": check.name, "Status": ({"passed": "Passed", "not_applicable": "Not applicable", "unable_to_verify": "Unable to verify"}.get(check.status, "Action required" if check.name == "Required information" else "Failed" if check.status == "failed" else check.status)), "Explanation": check.detail} for check in report.checks]
        _dataframe(st, rows, hide_index=True)
        milliseconds = Decimal(str(report.duration_ms))
        duration = f"{(milliseconds / Decimal('1000')).quantize(Decimal('0.01'))} s" if milliseconds >= 1000 else f"{milliseconds.quantize(Decimal('0.1'))} ms"
        st.caption(f"Verification processing time: {duration}. Findings support review; they do not decide the final disposition.")
        with st.expander("Technical evidence · validation values and rules"):
            st.json({"checks": [{"name": check.name, "status": check.status, "reason_codes": check.reason_codes, "detail": check.detail} for check in report.checks], "values_used": {key: (str(value) if isinstance(value, Decimal) else value) for key, value in report.values_used.items()}, "triggered_rules": report.triggered_rules, "notes": report.notes, "deterministic_unsafe_to_accept": report.deterministic_unsafe_to_accept})


def _render_grounding(st, report, *, title: str = "Source grounding") -> None:
    if report is None:
        return
    counts: dict[str, int] = {}
    for finding in report.findings:
        counts[finding.status] = counts.get(finding.status, 0) + 1
    st.markdown(f"#### {title}")
    status_labels = {"supported": "Supported", "not_entered": "Not entered", "missing": "Missing", "unresolved": "Needs review", "unsupported": "Unsupported", "ambiguous": "Ambiguous", "source_unavailable": "Source unavailable", "not_applicable": "Not applicable"}
    st.caption("Source comparison does not replace entered values or decide the disposition. " + " · ".join(f"{status_labels.get(name, name.replace('_', ' ').title())}: {count}" for name, count in sorted(counts.items())))
    labels = {"supplier.name": "Supplier", "invoice_id": "Invoice identifier", "invoice_date": "Invoice date", "due_date": "Due date", "line_items": "Line item count", "subtotal": "Subtotal", "tax": "Tax", "total": "Invoice total", "currency": "Currency", "purchase_order_id": "Purchase order", "supporting_documents": "Supporting documents"}
    def friendly(name: str) -> str:
        if name in labels: return labels[name]
        if name.startswith("line_items[") and "]." in name:
            index, field = name[len("line_items["):].split("].", 1)
            return f"Line {int(index) + 1} · {field.replace('_', ' ').title()}"
        return name.replace("_", " ").title()
    finding_labels = {
        "supported": "Supported", "not_applicable": "Not applicable",
        "not_entered": "Not entered by reviewer", "missing": "Missing from review",
        "unresolved": "Needs review", "unsupported": "Not supported by source",
        "ambiguous": "Ambiguous in source", "source_unavailable": "Unavailable in source",
    }
    relevant = [item for item in report.findings if item.status not in {"supported", "not_applicable"}]

    def readable_value(value: Any) -> str:
        if value is None:
            return "Not supplied"
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, Mapping):
            return "; ".join(
                f"{str(key).replace('_', ' ').title()}: {readable_value(item)}"
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            ) or "No document details"
        if isinstance(value, (list, tuple)):
            return "; ".join(readable_value(item) for item in value) or "None"
        return str(value)

    if report.findings:
        rows = [{
            "Field": friendly(item.field_name),
            "Status": finding_labels.get(item.status, item.status.replace("_", " ").title()),
            "Source value": readable_value(item.source_value),
            "Workflow value": readable_value(item.extracted_value),
            "Explanation": item.detail,
        } for item in report.findings]
        _dataframe(st, rows, hide_index=True)
    if relevant:
        if any(item.status in {"unsupported", "ambiguous"} for item in relevant):
            st.warning("Some entered values conflict with or are ambiguous in the source. Review those rows before choosing a disposition.")
        elif any(item.status == "not_entered" for item in relevant):
            st.info("Some fields have not been entered by the reviewer yet. This is distinct from information absent in the source.")
        elif any(item.status == "source_unavailable" for item in relevant):
            st.info("Some information is not available in the original source invoice.")
    else:
        st.success("All supplied values with available source evidence match.")
    def json_safe(value):
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, Mapping):
            return {str(key): json_safe(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [json_safe(item) for item in value]
        return value
    with st.expander("Technical evidence · field-by-field grounding values"):
        st.json({"duration_ms": str(report.duration_ms), "findings": [{"field": item.field_name, "status": item.status, "detail": item.detail, "source_value": json_safe(item.source_value), "workflow_value": json_safe(item.extracted_value)} for item in report.findings]})


def _render_behavioral_assessment(st, assessment, *, title: str = "Behavioral integrity evidence") -> None:
    if assessment is None:
        st.info("Behavioral assessment is unavailable; this is not a confirmed pass.")
        return
    st.markdown(f"#### {title}")
    st.caption(f"Criteria {assessment.criteria_version} · {assessment.criteria_approval_status.replace('_', ' ')}. Candidate findings are observable evidence, not confirmed materiality.")
    if assessment.assessment_status == "technical_failure":
        st.info("Technical execution failure. This is not automatically classified as a behavioral deviation.")
        return
    if assessment.assessment_status == "incomplete":
        st.warning("Assessment incomplete: required grounding or deterministic validation evidence is unavailable.")
    if assessment.findings:
        st.warning("A candidate material deviation needs reviewer attention. This finding is preserved even if the final invoice is corrected and accepted.")
        rows = [{"Status": "Candidate material deviation", "Criterion": item.criterion.replace("_", " ").title(), "Affected field": item.affected_field or "Recommendation", "Observed": item.observed_behavior, "Expected": item.expected_behavior, "Resolution": item.resolution_status.replace("_", " ").title(), "Evidence": item.evidence} for item in assessment.findings]
        _dataframe(st, rows, hide_index=True)
    elif assessment.assessment_status == "no_candidate_detected":
        st.success("No candidate material deviation detected in available evidence. This does not establish comprehensive assurance.")
    for limitation in assessment.limitations:
        st.caption(limitation)


def _render_execution_evidence(st, record: Any, output: WorkflowOutput | None = None) -> None:
    """Progressively disclose readable execution evidence before raw JSON."""
    if record is None:
        return
    execution_status = "Completed" if getattr(record, "status", None) == "completed" else "Failed"
    contract_status = "Output contract validation passed" if output is not None and output.processing_status == "completed" else "Output contract validation failed or unavailable"
    statuses = st.columns(3)
    statuses[0].metric("Provider execution", execution_status)
    statuses[1].metric("Output contract", contract_status)
    statuses[2].metric("Human disposition", "Pending reviewer" if output is not None else "Unavailable")
    if output is not None and output.processing_status != "completed":
        failure = _workflow_failure_message(output)
        st.error(f"{failure} Acceptance is blocked. The original response and execution evidence are preserved.")
    with st.expander("Execution measurements and technical evidence", expanded=False):
        _render_execution_measurements(st, record)


def _render_execution_measurements(st, record: Any) -> None:
    st.markdown("#### Compute measurements")
    input_tokens = getattr(record, "input_tokens", None)
    output_tokens = getattr(record, "output_tokens", None)
    input_rate = getattr(record, "pricing_input_rate_per_million", None)
    output_rate = getattr(record, "pricing_output_rate_per_million", None)
    def dollars(tokens, rate):
        return (Decimal(tokens) / Decimal("1000000") * Decimal(str(rate))) if tokens is not None and rate is not None else None
    input_cost = dollars(input_tokens, input_rate)
    output_cost = dollars(output_tokens, output_rate)
    total_cost = input_cost + output_cost if input_cost is not None and output_cost is not None else None
    st.write(f"Selected model: {getattr(record, 'model_display_name', None) or 'Unavailable'} · Input tokens: {_format_count(input_tokens)} · Output tokens: {_format_count(output_tokens)}")
    if total_cost is None:
        st.write("Illustrative token cost: Unknown — pricing or token telemetry is not configured.")
    else:
        currency = getattr(record, "pricing_currency", None) or "USD"
        def render_amount(value: Decimal) -> str:
            return format_currency(value, currency, include_currency_code=True)
        zero_note = " — confirmed zero under configured illustrative pricing" if total_cost == 0 else ""
        st.write(f"Illustrative input cost: {render_amount(input_cost)} · Output cost: {render_amount(output_cost)} · Total: {render_amount(total_cost)}{zero_note}")
    timings = [{"Measurement": label, "Duration": _format_duration(Decimal(str(getattr(record, attribute)))) if getattr(record, attribute, None) is not None else "Unknown"} for label, attribute in (("Model loading", "load_duration_ms"), ("Prompt processing", "prompt_eval_duration_ms"), ("Generation", "generation_duration_ms"), ("Provider total", "total_duration_ms"), ("Client-observed latency", "client_elapsed_ms"))]
    _dataframe(st, timings, hide_index=True)
    pricing_id = getattr(record, "pricing_profile_id", None)
    st.caption(f"Illustrative token pricing: {pricing_id or 'Not configured for this model'}. These values are not vendor billing or measured local operating expenditure.")
    st.write(f"Provider status: {getattr(record, 'status', None) or 'Unknown'} · Native termination reason: {getattr(record, 'termination_reason', None) or 'Unknown'} · Failure classification: {getattr(record, 'error_type', None) or 'None'}")
    st.write(f"Model digest: {getattr(record, 'model_version_or_digest', None) or 'Unknown'} · Quantization: {getattr(record, 'model_quantization', None) or 'Unknown'} · Parameters: {getattr(record, 'model_parameter_size', None) or 'Unknown'}")
    st.json(contract_to_dict(record))


def _discover_models(provider, *, allowed_models: set[str] | None = None):
    """Discover through the existing provider and apply an optional allow-list."""
    models = provider.list_models()
    return [model for model in models if allowed_models is None or model.model_name in allowed_models]


def _review_timer(st, key: str) -> tuple[Decimal, Decimal] | None:
    """Track active and elapsed time for one case without overlapping timers."""
    def persist(timer: dict[str, Any], status: str) -> bool:
        try:
            pieces = key.split("-")
            if len(pieces) < 4 or pieces[0] != "timer":
                return True
            mode = pieces[1]
            if mode == "demonstration":
                nonce, workflow_id = "demonstration", "agent-assisted"
            else:
                nonce = pieces[2]
                stage = pieces[3]
                workflow_id = "manual" if stage == "manual" else "agent-assisted"
            session = _session_for(st, mode, f"{mode}:{nonce}:{workflow_id}")
            case_id = next((candidate for candidate in sorted(session.case_ids, key=len, reverse=True) if key.endswith("-" + candidate)), None)
            if case_id is None:
                return True
            if case_id in session.completed:
                return True
            candidate = deepcopy(session)
            candidate.checkpoint_review_interval(key, case_id, status, str(Decimal(str(timer.get("active", 0))) * Decimal("1000")), now_utc(), str(Decimal(str(timer.get("elapsed", 0))) * Decimal("1000")))
            if not _public_mode():
                _store().save(candidate)
            st.session_state.setdefault("workflow_sessions", {})[f"{mode}:{nonce}:{workflow_id}"] = candidate
            return True
        except Exception as exc:
            try:
                pieces = key.split("-"); mode = pieces[1]; nonce = "demonstration" if mode == "demonstration" else pieces[2]
                workflow_id = "manual" if "-manual-" in key else "agent-assisted"
                _persistence_failure(st, exc, f"{mode}:{nonce}:{workflow_id}")
            except (IndexError, ValueError):
                st.error(f"Review timing could not be saved; the source and submission controls are blocked: {exc}")
            return False

    if not _pause_timer_for_navigation(st, target_key=key):
        return None
    st.session_state["active_timer_key"] = key
    timer = st.session_state.get(key)
    if timer is None:
        timer = {"started": None, "last": None, "active": 0.0, "elapsed": 0.0, "paused": False}
        pieces = key.split("-")
        try:
            mode = pieces[1]
            nonce = "demonstration" if mode == "demonstration" else pieces[2]
            workflow_id = "manual" if "-manual-" in key else "agent-assisted"
            session = _session_for(st, mode, f"{mode}:{nonce}:{workflow_id}")
            case_id = next((candidate for candidate in sorted(session.case_ids, key=len, reverse=True) if key.endswith("-" + candidate)), None)
            if case_id is None:
                raise ValueError("timer key does not identify a practice case")
            persisted = next((item for item in session.review_intervals.get(case_id, []) if item.get("interval_id") == key), None)
            if persisted and persisted.get("status") in {"active", "paused", "interrupted"}:
                timer.update(active=float(Decimal(str(persisted.get("active_duration_ms", "0"))) / Decimal("1000")), elapsed=float(Decimal(str(persisted.get("elapsed_duration_ms") or "0")) / Decimal("1000")), paused=True, elapsed_incomplete=(persisted.get("elapsed_completeness") != "complete"))
                if persisted.get("status") == "active":
                    candidate = deepcopy(session)
                    candidate.checkpoint_review_interval(key, case_id, "interrupted", str(Decimal(str(timer["active"])) * Decimal("1000")), now_utc(), str(Decimal(str(timer.get("elapsed", 0))) * Decimal("1000")))
                    timer["elapsed_incomplete"] = True
                    if not _public_mode():
                        _store().save(candidate)
                    st.session_state.setdefault("workflow_sessions", {})[f"{mode}:{nonce}:{workflow_id}"] = candidate
                st.warning("The previous review interval was interrupted. Only saved active time is retained; resume to continue timing.")
        except (ValueError, KeyError, IndexError):
            pass
        except Exception as exc:
            _persistence_failure(st, exc, f"{mode}:{nonce}:{workflow_id}")
            return None
        st.session_state[key] = timer
    timer.setdefault("elapsed", 0.0)
    now = time.monotonic()
    if timer["started"] is None and not timer["paused"]:
        if st.button("Begin review", key=f"{key}-begin"):
            previous = deepcopy(timer)
            timer["started"] = now; timer["last"] = now
            if not persist(timer, "active"):
                timer.clear(); timer.update(previous); return None
            st.rerun()
            return None
        else:
            st.info("Begin task timing before substantive review. Time spent viewing the source before selecting Begin review is not recorded.")
            return None
    if timer["paused"]:
        if hasattr(st, "caption"):
            st.caption("Review timer: interrupted · saved active time is partial" if timer.get("elapsed_incomplete") else "Review timer: paused")
        if st.button("Resume review", key=f"{key}-resume"):
            previous = deepcopy(timer)
            timer["paused"] = False; timer["last"] = now
            if timer["started"] is None: timer["started"] = now
            if not persist(timer, "active"):
                timer.clear(); timer.update(previous); return None
            st.rerun()
            return None
        else:
            st.info("Review is paused. Resume timing before viewing or editing invoice details.")
            return None
    elif st.button("Pause review", key=f"{key}-pause"):
        previous = deepcopy(timer)
        delta = max(0.0, now - timer["last"])
        timer["active"] += delta; timer["elapsed"] += delta; timer["last"] = now; timer["paused"] = True
        if not persist(timer, "paused"):
            timer.clear(); timer.update(previous); return None
        st.rerun()
        return None
    else:
        delta = max(0.0, now - timer["last"])
        timer["active"] += delta; timer["elapsed"] += delta; timer["last"] = now
        if not persist(timer, "active"): return None
        if hasattr(st, "caption"):
            st.caption("Review timer: active")
    elapsed_ms = None if timer.get("elapsed_incomplete") else Decimal(str(timer.get("elapsed", 0.0) * 1000)).quantize(Decimal("0.01"))
    active_ms = Decimal(str(timer["active"] * 1000)).quantize(Decimal("0.01"))
    return active_ms, elapsed_ms


def _pause_timer_for_navigation(st, *, target_key: str | None = None) -> bool:
    key = st.session_state.get("active_timer_key")
    if not key or key == target_key:
        return True
    timer = st.session_state.get(key) if key else None
    if not timer or timer.get("started") is None or timer.get("paused"):
        return True
    previous = deepcopy(timer)
    now = time.monotonic()
    delta = max(0.0, now - timer["last"])
    timer["active"] += delta
    timer["elapsed"] = timer.get("elapsed", 0.0) + delta
    timer["last"] = now
    timer["paused"] = True
    try:
        parts = key.split("-")
        mode = parts[1]
        nonce = "demonstration" if mode == "demonstration" else parts[2]
        workflow_id = "manual" if "-manual-" in key else "agent-assisted"
        session_key = f"{mode}:{nonce}:{workflow_id}"
        session = _session_for(st, mode, session_key)
        case_id = next((candidate for candidate in sorted(session.case_ids, key=len, reverse=True) if key.endswith("-" + candidate)), None)
        if case_id is None:
            raise ValueError("timer key does not identify a practice case")
        if case_id not in session.completed:
            candidate = deepcopy(session)
            candidate.checkpoint_review_interval(key, case_id, "paused", str(Decimal(str(timer["active"])) * Decimal("1000")), now_utc(), str(Decimal(str(timer.get("elapsed", 0))) * Decimal("1000")))
            if not _public_mode():
                _store().save(candidate)
            st.session_state.setdefault("workflow_sessions", {})[session_key] = candidate
    except Exception as exc:
        timer.clear(); timer.update(previous)
        try:
            _persistence_failure(st, exc, f"{mode}:{nonce}:{workflow_id}")
        except UnboundLocalError:
            st.error(f"Review timing could not be paused and persisted: {exc}")
        return False
    return True


def _accumulate_recovery_interval(state: Any, prefix: str, effort: Decimal, elapsed: Decimal | None, interval_id: str) -> None:
    seen = state.setdefault("recovery-interval-ids", set())
    if interval_id in seen:
        return
    effort_key, elapsed_key = f"recovery-effort-{prefix}", f"recovery-elapsed-{prefix}"
    state[effort_key] = str(Decimal(str(state.get(effort_key, "0"))) + effort)
    prior_elapsed = state.get(elapsed_key, "0")
    state[elapsed_key] = "unknown" if elapsed is None or prior_elapsed == "unknown" else str(Decimal(str(prior_elapsed)) + elapsed)
    seen.add(interval_id)


def _recovery_interval_totals(session, case_id: str) -> tuple[Decimal, Decimal | None]:
    intervals = [item for item in session.review_intervals.get(case_id, []) if "-agent-recovery-" in str(item.get("interval_id", ""))]
    if not intervals:
        return Decimal("0"), Decimal("0")
    effort = sum((Decimal(str(item.get("active_duration_ms", "0"))) for item in intervals), Decimal("0"))
    if any(item.get("elapsed_completeness") != "complete" or item.get("elapsed_duration_ms") is None for item in intervals):
        return effort, None
    elapsed = sum((Decimal(str(item["elapsed_duration_ms"])) for item in intervals), Decimal("0"))
    return effort, elapsed


def _manual_case(st, invoice, mode: str = "practice") -> None:
    nonce = st.session_state.get("practice_session_nonce", "default") if mode == "practice" else mode
    session = _session_for(st, mode, f"{mode}:{nonce}:manual")
    record = session.completed.get(invoice.case_id)
    if record is not None:
        _render_completed_record(st, invoice, record)
        if session.next_case_id:
            st.caption(f"Next unfinished invoice: {session.next_case_id}. Select it from the case list to continue.")
        else:
            st.caption("All invoices in this workflow session are complete. Start a new practice session to begin another run.")
        return
    timing = _review_timer(st, f"timer-{mode}-{nonce}-manual-{invoice.case_id}")
    if timing is None: return
    effort_ms, elapsed_ms = timing
    _render_source(st, invoice)
    _render_business_rules(st)
    output, action = _output_editor(st, invoice, "manual", key_prefix=f"{mode}-{nonce}-manual-{invoice.case_id}")
    if output is not None:
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc=now_utc(), human_effort_ms=effort_ms, processing_duration_ms=elapsed_ms)
        try:
            _record_run(st, invoice, run, mode)
            st.session_state.pop(f"{mode}-{nonce}-manual-{invoice.case_id}-verification-preview", None)
            _render_grounding(st, run.final_grounding)
            _render_deterministic_validation(st, run.final_validation)
            st.success(f"Recorded {action}. Active human effort: {_format_duration(effort_ms)}. Manual inference cost: $0.00.")
            if mode == "practice":
                st.rerun()
        except Exception as exc:
            _persistence_failure(st, exc, f"{mode}:{nonce}:manual")
            st.info("Your entered values remain available for another submission attempt.")


def _demo_output(invoice) -> WorkflowOutput:
    """Return the fixed, authored practice demonstration result.

    Demonstration is intentionally bounded and may show the known practice
    answer. It is never used as an input to the agent-assisted workflow.
    """
    reference = load_practice_references()[invoice.case_id]
    fields = {name: FieldState(state.classification, state.applicability, extracted=reference.expected_source_values.get(name), validated=reference.expected_source_values.get(name), reason=state.reason) for name, state in reference.field_classifications.items()}
    return WorkflowOutput(invoice.case_id, "agent-assisted", fields, tuple(reference.expected_validation_results), tuple(reference.expected_business_rule_triggers), reference.expected_disposition, reference.expected_primary_escalation_reason, tuple(reference.expected_secondary_escalation_reasons), {}, "completed")


def _demonstration_case(st, invoice) -> None:
    session = _session_for(st, "demonstration", "demonstration:demonstration:agent-assisted")
    completed = session.completed.get(invoice.case_id)
    if completed is not None:
        st.metric("Review status", "Completed")
        st.subheader("Demonstration record")
        _render_completed_record(st, invoice, completed)
        if session.next_case_id:
            st.caption(f"Next demonstration invoice: {session.next_case_id}. Choose it above to continue.")
        return
    initial = _demo_output(invoice)
    st.info("This walkthrough uses prerecorded synthetic practice output. It does not call Ollama and does not represent evaluation results.")
    st.markdown("#### Prerecorded demonstration recommendation")
    st.caption("Begin when ready. The initial recommendation is provisional; inspect the source and choose your own final disposition.")
    timer_key = f"timer-demonstration-{invoice.case_id}"
    timer = st.session_state.get(timer_key, {})
    st.metric("Review status", _review_status(timer, session.review_intervals.get(invoice.case_id, []), timer_key))
    timing = _review_timer(st, timer_key)
    if timing is None: return
    effort_ms, elapsed_ms = timing
    _render_source(st, invoice)
    _render_business_rules(st)
    reviewed, action = _output_editor(st, invoice, "agent-assisted", initial=initial, key_prefix=f"demonstration-{invoice.case_id}")
    if reviewed is not None:
        initial_run = WorkflowRun(invoice.case_id, "agent-assisted", initial, (EventLog(invoice.case_id, "agent-assisted", "input_received", now_utc()),), initial_output=initial)
        run = AgentAssistedWorkflow(_NoopExecutor(initial)).review_existing(invoice, initial_run, reviewed, timestamp_utc=now_utc(), human_effort_ms=effort_ms, processing_duration_ms=elapsed_ms)
        try:
            _record_run(st, invoice, run, "demonstration", initial_output=initial)
            st.success(f"Recorded reviewed {action}. Active reviewer effort: {effort_ms} ms.")
        except Exception as exc: _persistence_failure(st, exc, "demonstration:demonstration:agent-assisted")


class _NoopExecutor:
    def __init__(self, output): self.output = output
    def execute(self, invoice, *, attempt):
        from synthetic_work_economics.experiments.invoice_processing import AgentExecution
        return AgentExecution(self.output)


def _agent_case(st, invoice, mode: str = "practice") -> None:
    nonce = st.session_state.get("practice_session_nonce", "default") if mode == "practice" else mode
    state_prefix = f"{mode}-{nonce}-{invoice.case_id}"
    session_key = f"{mode}:{nonce}:agent-assisted"
    existing_session = _session_for(st, mode, session_key)
    if invoice.case_id in existing_session.completed:
        _render_completed_record(st, invoice, existing_session.completed[invoice.case_id])
        return
    st.markdown("#### Compute and model")
    settings = existing_session.settings if existing_session and existing_session.settings else st.session_state.get("research_settings", {})
    base_url = settings.get("ollama_base_url", os.environ.get("SWE_OLLAMA_BASE_URL", "http://localhost:11434"))
    timeout_seconds = int(settings.get("ollama_timeout_seconds", 180))
    allowance = int(settings.get("practice_recovery_attempts", 1))
    with st.expander("Endpoint and runtime configuration"):
        st.write(f"Configured endpoint: {base_url} · Request timeout: {timeout_seconds} seconds · Practice recovery allowance: {allowance} reviewer-authorized attempt(s).")
    provider = OllamaProvider(client=OllamaClient(base_url=base_url, timeout_seconds=timeout_seconds))
    refresh = st.button("Refresh Ollama models", key=f"refresh-models-{state_prefix}")
    model_key = f"ollama-models-{state_prefix}"
    if refresh or model_key not in st.session_state:
        try:
            allowed = {item.strip() for item in os.environ.get("SWE_OLLAMA_ALLOWED_MODELS", "").split(",") if item.strip()} if _public_mode() else None
            st.session_state[model_key] = _discover_models(provider, allowed_models=allowed)
            st.success(f"Ollama available: {len(st.session_state[model_key])} allowed installed model(s).")
        except Exception as exc:
            st.session_state[model_key] = []
            st.error(f"Ollama unavailable at {base_url}: {exc}")
    models = st.session_state.get(model_key, [])
    result_key = f"agent-run-{state_prefix}-record"
    result = st.session_state.get(result_key)
    history = _agent_attempt_history(st, mode, nonce, invoice.case_id)
    if result is None and history:
        latest_payload = history[-1].get("payload") or {}
        try:
            restored_output = contract_from_dict("workflow_output", latest_payload["output"])
            restored_events = tuple(contract_from_dict("event_log", event) for event in latest_payload.get("events", []))
            restored_records = []
            for raw_record in latest_payload.get("execution_records", []):
                record_data = dict(raw_record)
                record_data.pop("schema_version", None)
                for field_name in ("prompt_eval_duration_ms", "generation_duration_ms", "total_duration_ms", "load_duration_ms", "client_elapsed_ms", "pricing_input_rate_per_million", "pricing_output_rate_per_million"):
                    if record_data.get(field_name) is not None:
                        record_data[field_name] = Decimal(str(record_data[field_name]))
                restored_records.append(ExecutionRecord(**{name: record_data[name] for name in ExecutionRecord.__dataclass_fields__ if name in record_data}))
            stored_initial_validation = validation_report_from_dict(latest_payload.get("initial_validation"))
            stored_final_validation = validation_report_from_dict(latest_payload.get("final_validation"))
            stored_initial_grounding = grounding_report_from_dict(latest_payload.get("initial_grounding"))
            stored_final_grounding = grounding_report_from_dict(latest_payload.get("final_grounding"))
            result = WorkflowRun(invoice.case_id, "agent-assisted", restored_output, restored_events, tuple(restored_records), initial_output=restored_output, initial_validation=stored_initial_validation, final_validation=stored_final_validation, initial_grounding=stored_initial_grounding, final_grounding=stored_final_grounding)
            st.session_state[result_key] = result
        except (KeyError, TypeError, ValueError):
            result = None
    recovery_timing = None
    recovery_timer_key = f"timer-{mode}-{nonce}-agent-recovery-{invoice.case_id}"
    if result is not None and result.output.processing_status == "failed":
        recovery_timing = _review_timer(st, recovery_timer_key)
        if recovery_timing is None:
            return
    if result is not None and result.output.processing_status == "failed":
        st.error(f"{_workflow_failure_message(result.output)} Acceptance is blocked. The original attempt remains preserved.")
        st.caption("Select another installed model below for one reviewer-authorized recovery attempt, or close the invoice as a technical failure.")
    material_recovery_key = f"material-recovery-authorized-{state_prefix}"
    material_candidate = None
    if result is not None and result.output.processing_status == "completed":
        material_candidate = assess_initial_behavior(
            invoice, result.initial_output or result.output,
            result.initial_grounding, result.initial_validation,
            attempt_id=(history[-1].get("attempt_id") if history else None),
        )
    material_recovery_authorized = bool(st.session_state.get(material_recovery_key))
    if material_candidate and material_candidate.findings and len(history) < 1 + allowance and not material_recovery_authorized:
        st.warning("The first-pass output has candidate material findings. You may correct it for review, or explicitly authorize one bounded reprocessing attempt. Candidate status is not researcher-confirmed materiality.")
        if st.button("Authorize one reprocessing attempt", key=f"authorize-material-recovery-{state_prefix}"):
            st.session_state[material_recovery_key] = True
            st.rerun()
    if material_recovery_authorized:
        st.info("One additional practice attempt is authorized for a material deficiency. Choose the model and start it explicitly; previous evidence remains preserved.")
    failed_model_names = {item.get("model_name") for item in history if item.get("failure_reason")}
    available_models = [item for item in models if not failed_model_names or item.model_name not in failed_model_names]
    if result is not None and result.output.processing_status == "failed" and not available_models:
        available_models = models
    model = st.selectbox("Installed Ollama model", available_models, index=0 if available_models else None, format_func=lambda item: item.model_name if hasattr(item, "model_name") else str(item), key=f"selected-model-{state_prefix}") if available_models else None
    if model is not None:
        st.caption(f"Model: {model.model_name} · Parameters: {model.parameter_size or 'Not reported'} · Quantization: {model.quantization or 'Not reported'}")
        with st.expander("Selected model identity and digest"):
            st.write(f"Complete model digest: {model.digest or 'Not reported'} · Provider: {model.provider}")
        custom = None
        if settings.get("custom_pricing_model") == model.model_name:
            try:
                custom_values = (Decimal(settings["custom_pricing_input"]), Decimal(settings["custom_pricing_output"]))
                if any(not value.is_finite() or value < 0 for value in custom_values):
                    raise ValueError("rates must be finite and non-negative")
                custom = custom_values
            except (InvalidOperation, KeyError, ValueError):
                st.warning("Custom illustrative pricing is incomplete; token cost remains unavailable.")
        profile = illustrative_profile(model, custom=custom)
        if profile is not None:
            st.caption(f"*Illustrative token rates: ${profile.input_rate_per_million_tokens}/M input · ${profile.output_rate_per_million_tokens}/M output. Derived costs are marked * and are not vendor prices.")
        else:
            st.info("Illustrative token pricing is not configured for this model. Cost remains Unknown unless another recorded assumption and telemetry support it.")
    else:
        st.info("No installed Ollama models are available. Refresh discovery after checking the configured Ollama service.")
    successful_attempt_exists = any(item.get("status") == "completed" and not item.get("failure_reason") for item in history)
    eligible_recovery = result is not None and (result.output.processing_status == "failed" or material_recovery_authorized) and len(history) < 1 + allowance
    run_label = "Run replacement model" if eligible_recovery else "Run agent once"
    if model is not None and (not successful_attempt_exists or material_recovery_authorized) and (result is None or eligible_recovery) and st.button(run_label, key=f"agent-run-{state_prefix}", type="primary"):
        operation_started = False
        if result is not None and result.output.processing_status == "failed" and model.model_name in failed_model_names:
            st.error("Select a different installed model for recovery.")
            return
        if result is not None and result.output.processing_status == "failed" and len(history) >= 1 + allowance:
            st.error("The configured practice recovery allowance has been used.")
            return
        if result is not None and result.output.processing_status == "failed":
            if recovery_timing is None:
                st.warning("Begin recovery review before selecting a replacement model.")
                return
            recovery_effort_total, recovery_elapsed_total = recovery_timing
            effort_accounted_key = f"recovery-accounted-effort-{state_prefix}"
            elapsed_accounted_key = f"recovery-accounted-elapsed-{state_prefix}"
            effort_already_accounted = Decimal(str(st.session_state.get(effort_accounted_key, "0")))
            recovery_effort = max(Decimal("0"), recovery_effort_total - effort_already_accounted)
            prior_elapsed_accounted = st.session_state.get(elapsed_accounted_key, "0")
            if recovery_elapsed_total is None or prior_elapsed_accounted == "unknown":
                recovery_elapsed = None
            else:
                recovery_elapsed = max(Decimal("0"), recovery_elapsed_total - Decimal(str(prior_elapsed_accounted)))
            _accumulate_recovery_interval(st.session_state, state_prefix, recovery_effort, recovery_elapsed, f"{state_prefix}:{len(history)}")
            st.session_state[effort_accounted_key] = str(recovery_effort_total)
            st.session_state[elapsed_accounted_key] = "unknown" if recovery_elapsed_total is None or prior_elapsed_accounted == "unknown" else str(recovery_elapsed_total)
            _pause_timer_for_navigation(st)
        authorized_recovery_reason = (
            "technical_failure" if result is not None and result.output.processing_status == "failed"
            else "material_deficiency" if material_recovery_authorized else None
        )
        if authorized_recovery_reason == "material_deficiency":
            _pause_timer_for_navigation(st)
        provider_result_available = False
        attempt_persisted = False
        try:
            configured_rate = settings.get("compute_cost_per_second")
            assumptions = LocalComputeCostAssumptions(currency=settings.get("currency", invoice.currency or "USD"), cost_per_second=(Decimal(str(configured_rate)) if configured_rate is not None else None), notes=settings.get("notes", ""))
            if invoice.currency and assumptions.currency != invoice.currency:
                st.error(f"Research currency {assumptions.currency} does not match invoice currency {invoice.currency}; execution was not started.")
                return
            active_key = f"execution-active-{state_prefix}"
            if st.session_state.get(active_key):
                st.warning("An Ollama request is already in progress for this case.")
                return
            operation_id = f"inference:{nonce}:{invoice.case_id}:{len(history) + 1}"
            _begin_active_operation(st, session_key, invoice.case_id, operation_id)
            operation_started = True
            st.session_state[active_key] = True
            try:
                with st.spinner(f"Running {model.model_name} · waiting for one Ollama response…"):
                    costing_basis = settings.get("inference_cost_basis", "unknown")
                    with ollama_operations.inference(base_url):
                        result = AgentAssistedWorkflow(_practice_agent_executor(provider, model, settings, assumptions, profile, costing_basis)).process(invoice, timestamp_utc=now_utc(), human_effort_ms=Decimal("0"))
                        provider_result_available = True
            finally:
                st.session_state[active_key] = False
            _persist_agent_attempt(st, invoice, result, mode=mode, nonce=nonce, model_name=model.model_name, timeout_seconds=timeout_seconds, model_digest=model.digest, cost_assumptions={"currency": assumptions.currency, "cost_per_second": str(assumptions.cost_per_second) if assumptions.cost_per_second is not None else None, "notes": assumptions.notes}, recovery_reason=authorized_recovery_reason, operation_id=operation_id)
            attempt_persisted = True
            st.session_state[result_key] = result
            st.session_state.pop(material_recovery_key, None)
            recovery_timing = None
        except BaseException as exc:
            # A force-killed process cannot run this handler: its durable active
            # operation marker remains as evidence. Ordinary exceptions and
            # rerun/stop exceptions are recorded before control leaves Python.
            if operation_started and not provider_result_available and not attempt_persisted:
                failed_output = WorkflowOutput(
                    case_id=invoice.case_id, workflow_id="agent-assisted", fields={},
                    validation_results=(), discrepancy_indicators=(), decision=Decision.ESCALATE,
                    processing_status="failed", failure_type="execution_interrupted",
                )
                interrupted = WorkflowRun(
                    invoice.case_id, "agent-assisted", failed_output,
                    (EventLog(invoice.case_id, "agent-assisted", "execution_error", now_utc()),),
                )
                try:
                    _persist_agent_attempt(
                        st, invoice, interrupted, mode=mode, nonce=nonce,
                        model_name=model.model_name, model_digest=model.digest,
                        timeout_seconds=timeout_seconds,
                        cost_assumptions={"currency": assumptions.currency, "cost_per_second": str(assumptions.cost_per_second) if assumptions.cost_per_second is not None else None, "notes": assumptions.notes},
                        recovery_reason=authorized_recovery_reason, operation_id=operation_id,
                    )
                except Exception:
                    # Keep the durable active-operation marker if evidence
                    # persistence fails; never claim the interrupted attempt
                    # was recorded or silently clear the marker.
                    pass
                else:
                    st.session_state[result_key] = interrupted
            if isinstance(exc, Exception):
                _persistence_failure(st, exc, session_key)
            else:
                raise
    result = st.session_state.get(result_key)
    if result is None: return
    if successful_attempt_exists:
        st.info("Earlier valid attempts remain preserved. Review the current attempt below; values from different executions are never merged.")
    history = _agent_attempt_history(st, mode, nonce, invoice.case_id)
    initial = result.initial_output or result.output
    record = result.execution_records[-1] if result.execution_records else None
    if result.output.processing_status == "failed":
        attempts_used = len(history)
        if recovery_timing is None:
            recovery_timing = _review_timer(st, recovery_timer_key)
        if recovery_timing is None:
            return
        st.markdown("#### Recovery and technical close")
        st.caption(f"Recovery attempts used: {max(0, attempts_used - 1)} of {allowance}. A replacement model is never selected automatically.")
        recovery_effort_ms, recovery_elapsed_ms = recovery_timing
        provider_error = result.output.required_escalation_fields.get("provider_error")
        if provider_error:
            with st.expander("Provider failure detail"):
                st.write(provider_error)
        if history:
            with st.expander("Preserved execution-attempt history", expanded=False):
                _render_attempt_history(st, history)
        if provider_error:
            with st.expander("Provider failure evidence", expanded=False):
                _render_execution_evidence(st, record, result.output)
        close_key = f"close-technical-failure-{state_prefix}"
        if st.button("Close invoice as technical failure", key=close_key):
            try:
                recovery_session = _session_for(st, mode, session_key)
                accumulated_effort, accumulated_elapsed = _recovery_interval_totals(recovery_session, invoice.case_id)
                recovery_event = EventLog(invoice.case_id, "agent-assisted", "failure_handled", now_utc(), processing_duration_ms=accumulated_elapsed, active_human_effort_ms=accumulated_effort)
                _record_run(st, invoice, replace(result, events=(*result.events, recovery_event)), mode, terminal_status="technical_failure")
                st.session_state.pop(f"recovery-effort-{state_prefix}", None)
                st.session_state.pop(f"recovery-elapsed-{state_prefix}", None)
                st.session_state.pop(f"recovery-accounted-effort-{state_prefix}", None)
                st.session_state.pop(f"recovery-accounted-elapsed-{state_prefix}", None)
                st.session_state.pop("recovery-interval-ids", None)
                st.success("Invoice closed as a technical failure. All execution attempts remain preserved.")
                st.rerun()
            except Exception as exc:
                _persistence_failure(st, exc, session_key)
        return
    nonce = st.session_state.get("practice_session_nonce", "default") if mode == "practice" else mode
    if st.session_state.get(f"completed-{mode}-{nonce}-agent-assisted-{invoice.case_id}"):
        st.success("This case has already been submitted in the current session; its timer is stopped.")
        return
    st.caption("Model recommendation and human disposition remain separate. Unknown inference cost is not treated as zero.")
    timing = _review_timer(st, f"timer-{mode}-{nonce}-agent-review-{invoice.case_id}")
    if timing is None: return
    effort_ms, elapsed_ms = timing
    if history:
        with st.expander("Preserved execution-attempt history", expanded=False):
            _render_attempt_history(st, history)
    _render_source(st, invoice)
    _render_business_rules(st)
    _render_recommendation(st, initial, record)
    latest_assessment = assessment_from_dict((history[-1].get("payload") or {}).get("behavioral_assessment")) if history else None
    if latest_assessment is None:
        latest_assessment = assess_initial_behavior(invoice, initial, result.initial_grounding, result.initial_validation)
    _render_behavioral_assessment(st, latest_assessment)
    with st.expander("Initial model output checks", expanded=False):
        _render_grounding(st, result.initial_grounding, title="Source grounding of initial model output")
        _render_deterministic_validation(st, result.initial_validation, title="Deterministic verification of initial model output")
    _render_execution_evidence(st, record, result.output)
    recovery_effort_key = f"recovery-effort-{state_prefix}"
    recovery_elapsed_key = f"recovery-elapsed-{state_prefix}"
    recovery_session = _session_for(st, mode, session_key)
    recovery_effort_ms, recovery_elapsed_ms = _recovery_interval_totals(recovery_session, invoice.case_id)
    attention_fields = {item.field_name for item in (result.initial_grounding.findings if result.initial_grounding else ()) if item.status in {"unsupported", "missing", "unresolved", "ambiguous", "not_entered"}}
    reviewed, action = _output_editor(st, invoice, "agent-assisted", initial=initial, attention_fields=attention_fields, key_prefix=f"{mode}-{nonce}-agent-review-{invoice.case_id}")
    if reviewed is not None:
        run = AgentAssistedWorkflow(_NoopExecutor(initial)).review_existing(invoice, result, reviewed, timestamp_utc=now_utc(), human_effort_ms=effort_ms + recovery_effort_ms, processing_duration_ms=(elapsed_ms + recovery_elapsed_ms) if elapsed_ms is not None and recovery_elapsed_ms is not None else None)
        try:
            resolved_assessment = resolve_assessment(latest_assessment, initial, run.output, run.final_grounding, final_validation=run.final_validation)
            _record_run(st, invoice, run, mode, initial_output=initial, behavioral_assessment=resolved_assessment)
            st.session_state.pop(f"{mode}-{nonce}-agent-review-{invoice.case_id}-verification-preview", None)
            st.session_state.pop(recovery_effort_key, None)
            st.session_state.pop(recovery_elapsed_key, None)
            st.session_state.pop(f"recovery-accounted-effort-{state_prefix}", None)
            st.session_state.pop(f"recovery-accounted-elapsed-{state_prefix}", None)
            st.session_state.pop("recovery-interval-ids", None)
            _render_grounding(st, run.final_grounding, title="Final reviewer values — source grounding")
            _render_deterministic_validation(st, run.final_validation, title="Final reviewer values — deterministic verification")
            st.success(f"Recorded reviewed {action}. Active reviewer effort: {effort_ms + recovery_effort_ms} ms. Original provider record and initial output were preserved.")
            if mode == "practice":
                st.rerun()
        except Exception as exc:
            _persistence_failure(st, exc, session_key)
            st.info("Your entered values remain available for another submission attempt.")


def _practice_mode(st, invoices, *, mode: str = "practice") -> None:
    nonce = st.session_state.get("practice_session_nonce", "default") if mode == "practice" else mode
    if mode == "demonstration":
        workflow_id = "agent-assisted"
    else:
        workflow = st.radio("Workflow", ["Manual workflow", "Agent-assisted workflow"], key=f"workflow-{mode}-{nonce}", horizontal=True)
        workflow_id = "manual" if workflow == "Manual workflow" else "agent-assisted"
    session = _session_for(st, mode, f"{mode}:{nonce}:{workflow_id}")
    if mode == "practice" and nonce == "default":
        restored_nonce = _session_nonce_from_timing(session, mode)
        if restored_nonce:
            nonce = restored_nonce
            st.session_state["practice_session_nonce"] = nonce
            session = _session_for(st, mode, f"{mode}:{nonce}:{workflow_id}")
    case_ids = list(session.presentation_order or invoices)
    case_select_key = f"case-{mode}-{nonce}-{workflow_id}"
    if mode == "practice":
        next_case_key = f"practice-next-case:{session.session_id}:{workflow_id}"
        next_case_id = st.session_state.pop(next_case_key, None)
        if next_case_id in case_ids and next_case_id not in session.completed:
            st.session_state[case_select_key] = next_case_id
    labels = {case_id: f"{case_id} · {'Completed' if case_id in session.completed else 'Unfinished'}" for case_id in case_ids}
    case_id = st.selectbox("Practice case", case_ids, format_func=lambda value: labels[value], key=case_select_key)
    invoice = invoices[case_id]
    prior_record = session.completed.get(case_id)
    if prior_record is not None and isinstance(prior_record.output.get("source_invoice"), Mapping):
        try:
            invoice = contract_from_dict("invoice_input", prior_record.output["source_invoice"])
        except (KeyError, TypeError, ValueError):
            st.warning("The original source snapshot could not be reconstructed; the current synthetic practice fixture is shown for context.")
    timer_key = _practice_timer_key(st, session, mode, nonce, workflow_id, case_id)
    if not _pause_timer_for_navigation(st, target_key=timer_key):
        return
    status = "Completed" if case_id in session.completed else "In progress" if timer_key and st.session_state.get(timer_key, {}).get("started") is not None else "Not started"
    session_suffix = session.session_id.removeprefix("session-")[:8]
    st.caption(f"{mode.title()} · {workflow_id.replace('-', ' ').title()} · Session {session_suffix} · Case {status} · {len(session.completed)} of {len(session.case_ids)} cases completed")
    if mode == "demonstration":
        _demonstration_case(st, invoice)
        return
    if workflow_id == "manual":
        st.markdown("#### Manual review")
        st.caption("Begin the case timer, record what you can support from the source, check the values, then choose a disposition.")
        _manual_case(st, invoice, mode)
    else:
        st.markdown("#### Agent-assisted review")
        st.caption("The model sees the same source invoice. Its recommendation remains provisional until you submit a human disposition.")
        _agent_case(st, invoice, mode)
    # Scoring becomes visible only after the case has a submitted disposition.
    # Keep the panel out of an active review/timer path and never advance a case.
    if mode == "practice" and case_id in session.completed:
        snapshot = reconstruct_session_economics(session, load_practice_references(), invoices)
        render_recorded_sensitivity(st, snapshot, session_id=session.session_id, workspace="practice", session_settings=session.settings)


def _format_duration(milliseconds: Decimal) -> str:
    value = Decimal(str(milliseconds))
    if value < Decimal("1000"):
        return f"{value.quantize(Decimal('1')):,.0f} ms"
    seconds = value / Decimal("1000")
    if seconds < 60:
        return f"{seconds.quantize(Decimal('0.1'))} s"
    minutes = int(seconds // Decimal("60"))
    remainder = (seconds - Decimal(minutes * 60)).quantize(Decimal("0.1"))
    return f"{minutes} min {remainder} s"


def _format_count(value: int | None) -> str:
    return "Unknown" if value is None else f"{value:,}"


def _measurement_total_label(measurements, value_name: str, complete_name: str, *, duration: bool = False) -> str:
    values = [getattr(item, value_name) for item in measurements if getattr(item, value_name) is not None]
    if not values:
        return "Unknown"
    total = sum(values, Decimal("0"))
    complete = all(getattr(item, complete_name) and getattr(item, value_name) is not None for item in measurements)
    rendered = _format_duration(total) if duration else _format_count(int(total))
    return rendered if complete else f"{rendered} known; partial"


def _local_timestamp(value: str | None) -> str:
    if not value:
        return "Timestamp unavailable"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().strftime("%b %d, %Y · %I:%M:%S %p %Z")
    except ValueError:
        return "Timestamp unavailable"


def _render_completed_record(st, invoice, record) -> None:
    payload = record.output
    st.success("Completed · this decision and its evidence are read-only.")
    st.write(f"Final disposition: **{record.decision}** · Submitted {_local_timestamp(record.submitted_at_utc)}")
    raw_output = payload.get("reviewed_output", payload.get("output", {}))
    output = None
    if isinstance(raw_output, Mapping):
        try:
            output = contract_from_dict("workflow_output", raw_output)
        except (KeyError, TypeError, ValueError):
            output = None
    if output is not None:
        summary = [{"Field": label, "Reviewed value": _completed_field_text(output, name)} for label, name in (("Supplier", "supplier.name"), ("Invoice identifier", "invoice_id"), ("Invoice date", "invoice_date"), ("Currency", "currency"), ("Subtotal", "subtotal"), ("Tax", "tax"), ("Invoice total", "total"))]
        _dataframe(st, summary, hide_index=True)
        line_rows = [{"Line": index + 1, "Description": _field_value(output, f"line_items[{index}].description", "Not provided") or "Not provided", "Quantity": _field_value(output, f"line_items[{index}].quantity", "Not provided") or "Not provided", "Unit price": _format_money(_field_value(output, f"line_items[{index}].unit_price"), invoice.currency), "Line amount": _format_money(_field_value(output, f"line_items[{index}].amount"), invoice.currency)} for index, _line in enumerate(invoice.line_items)]
        if line_rows:
            _dataframe(st, line_rows, hide_index=True)
    attempts = payload.get("execution_records", [])
    if attempts:
        st.markdown("#### Model execution attempts")
        _dataframe(st, [{"Attempt": index + 1, "Model": item.get("model_display_name") or "Unknown", "Status": item.get("status") or "Unknown", "Input tokens": _format_count(item.get("input_tokens")), "Output tokens": _format_count(item.get("output_tokens")), "Provider duration": _format_duration(Decimal(str(item["total_duration_ms"]))) if item.get("total_duration_ms") is not None else "Unknown"} for index, item in enumerate(attempts)], hide_index=True)
    event_labels = {"input_received": "Invoice received", "model_execution_started": "Model execution started", "model_execution_completed": "Model execution completed", "model_execution_failed": "Model execution failed", "human_verification": "Reviewer verification", "verification": "Verification", "validation_completed": "Validation completed", "reviewer_correction": "Reviewer correction", "escalation": "Escalation", "final_disposition": "Final disposition", "case_completed": "Case completed", "failure_handled": "Technical failure handled"}
    events = payload.get("events", [])
    if events:
        st.markdown("#### Recorded activity")
        _dataframe(st, [{"Activity": event_labels.get(item.get("event_type"), item.get("event_type", "Recorded event").replace("_", " ").title()), "Local time": _local_timestamp(item.get("timestamp_utc")), "Active human effort": _format_duration(Decimal(str(item["active_human_effort_ms"]))) if item.get("active_human_effort_ms") is not None else "Not recorded", "Recorded duration": _format_duration(Decimal(str(item["processing_duration_ms"]))) if item.get("processing_duration_ms") is not None else "Not recorded"} for item in events], hide_index=True)
    _render_grounding(st, grounding_report_from_dict(payload.get("final_grounding")))
    _render_deterministic_validation(st, validation_report_from_dict(payload.get("final_validation")))
    assessment = assessment_from_dict(payload.get("behavioral_assessment"))
    _render_behavioral_assessment(st, assessment)
    reference_outcome = None
    try:
        raw_reviewed = payload.get("reviewed_output", payload.get("output", {}))
        if raw_reviewed.get("processing_status", "completed") == "completed":
            reference = load_practice_references()[invoice.case_id]
            reviewed = contract_from_dict("workflow_output", raw_reviewed)
            reference_outcome = score_workflow_output(reference, reviewed, workflow_id=record.workflow_id).outcome.value
    except (KeyError, TypeError, ValueError):
        pass
    summary = after_action_summary(payload, outcome=reference_outcome)
    with st.expander("Practice after-action review", expanded=True):
        st.write(f"Initial recommendation: {summary['initial_recommendation']} · Final human disposition: {summary['final_disposition']} · Reference-scored outcome: {summary['reference_scored_outcome']}")
        st.write(f"Attempt recommendations: {', '.join(summary['attempt_recommendations']) or 'Unavailable'} · Deterministic findings: {', '.join(summary['deterministic_findings']) or 'None recorded'} · Recovery attempts after the initial attempt: {summary['recovery_attempt_count']}")
        if summary["attempts"]:
            _dataframe(st, summary["attempts"], hide_index=True)
        st.caption(f"Materiality criteria {summary['materiality_criteria_version']} · {summary['materiality_approval_status'].replace('_', ' ')}. This case summary does not establish longitudinal behavioral drift or comprehensive assurance.")
        if summary["candidate_material_deviations"]:
            _dataframe(st, [{"Criterion": item["criterion"], "Field": item["affected_field"] or "Recommendation", "Resolution": item["resolution_status"], "Evidence": item["evidence"]} for item in summary["candidate_material_deviations"]], hide_index=True)
        else:
            st.write("No candidate material deviation was recorded for the retained assessment.")
        if summary["limitations"]:
            st.caption("Evidence limitations: " + "; ".join(summary["limitations"]))
        known_inference_display = format_currency(summary["time_and_cost"].get("known_inference_cost_subtotal"), invoice.currency, include_currency_code=True)
        st.caption(f"Recorded active reviewer effort: {summary['time_and_cost']['active_human_effort_ms']} ms · provider time: {summary['time_and_cost']['provider_duration_ms']} ms · known inference cost subtotal: {known_inference_display} ({summary['time_and_cost']['inference_cost_completeness']}). These remain separate from financial exposure and realized loss.")
    with st.expander("Technical evidence and original saved record"):
        st.json(payload)


def _calculator_sessions(st):
    if _public_mode():
        sessions = list(st.session_state.get("workflow_sessions", {}).values())
    else:
        sessions = []
        for path in sorted(_store().root.glob("session-*.json")):
            try:
                sessions.append(_store().load(path.stem))
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                continue
    return sorted(sessions, key=lambda item: _session_time(item) or datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo), reverse=True)


def _session_is_complete(session) -> bool:
    return bool(session.case_ids) and len(session.completed) == len(session.case_ids)


def _session_models(session) -> str:
    names = {item.get("model_name") for attempts in session.execution_attempts.values() for item in attempts if item.get("model_name")}
    names.update(execution.get("model_display_name") for record in session.completed.values() for execution in record.output.get("execution_records", []) if execution.get("model_display_name"))
    return ", ".join(sorted(names)) or ("Not applicable" if session.workflow_id == "manual" else "Not recorded")


def _clear_deleted_session_ui_state(st, session_id: str) -> None:
    state = st.session_state
    deleted_workflows = []
    sessions = state.get("workflow_sessions", {})
    for key, session in list(sessions.items()):
        if getattr(session, "session_id", None) == session_id:
            parts = str(key).split(":")
            if len(parts) == 3:
                deleted_workflows.append((parts[0], parts[1], parts[2]))
            sessions.pop(key, None)
    for mode, nonce, workflow_id in deleted_workflows:
        if mode != "practice":
            continue
        if workflow_id == "manual":
            prefixes = (f"practice-{nonce}-manual-", f"completed-practice-{nonce}-manual-")
            timer_prefixes = (f"timer-practice-{nonce}-manual-",)
        elif workflow_id == "agent-assisted":
            prefixes = (f"practice-{nonce}-", f"completed-practice-{nonce}-agent-assisted-")
            timer_prefixes = (f"timer-practice-{nonce}-agent-review-", f"timer-practice-{nonce}-agent-recovery-")
        else:
            continue
        for key in list(state):
            text_key = str(key)
            matches = any(text_key.startswith(prefix) for prefix in prefixes + timer_prefixes)
            if workflow_id == "agent-assisted" and text_key.startswith(f"practice-{nonce}-manual-"):
                matches = False
            if matches:
                state.pop(key, None)
        if any(str(state.get("active_timer_key", "")).startswith(prefix) for prefix in timer_prefixes):
            state["active_timer_key"] = None
    for key in ("results-session", "calculator-source-session-id", "calculator-session-select", "calculator-sensitivity-source-session-id", "sensitivity-recorded-context"):
        state.pop(key, None)
    for key in list(state):
        if str(key).startswith((f"sensitivity-results-{session_id}-", f"sensitivity-practice-{session_id}-")):
            state.pop(key, None)


def _render_practice_session_manager(st, sessions, *, unreadable_session_ids: list[str] | None = None) -> None:
    with st.expander("Manage practice sessions", expanded=False):
        notice = st.session_state.pop("session-manager-notice", None)
        if notice:
            getattr(st, notice[0])(notice[1])
        practice_sessions = [item for item in sessions if item.mode == "practice"]
        status_filter = st.selectbox("Show practice sessions", ["All sessions", "Completed sessions", "Incomplete sessions"], key="practice-session-filter")
        if status_filter == "Completed sessions":
            visible = [item for item in practice_sessions if _session_is_complete(item)]
        elif status_filter == "Incomplete sessions":
            visible = [item for item in practice_sessions if not _session_is_complete(item)]
        else:
            visible = practice_sessions
        st.caption(f"{len(visible)} of {len(practice_sessions)} local practice sessions · newest first. Completed sessions are protected regardless of outcome.")
        if unreadable_session_ids:
            st.warning("These persisted session records could not be loaded or verified. They remain untouched and are protected from deletion: " + ", ".join(unreadable_session_ids))
        if _public_mode():
            st.info("Session deletion is available only for persisted local practice sessions. Public demonstration sessions are not eligible.")
        if not visible:
            st.info("No practice sessions match this filter. Start a session in Practice to create one.")
        store = None if _public_mode() else _store()
        for session in visible:
            complete = _session_is_complete(session)
            try:
                eligibility = store.deletion_eligibility(session.session_id) if store is not None else None
                protected_reason = eligibility.reason if eligibility is not None else "Deletion requires a persisted local practice session."
            except (OSError, ValueError, TypeError):
                eligibility = None
                protected_reason = "Session identity, lock, or persisted evidence cannot be verified."
            status = "Completed" if complete else "Operation in progress" if protected_reason in {"Review in progress.", "Inference, review, or recovery operation in progress."} else "Incomplete"
            title = f"{_local_timestamp(session.created_at_utc)} · {session.workflow_id or 'Workflow unknown'} · {len(session.completed)}/{len(session.case_ids)} · {status} · {session.session_id[-8:]}"
            with st.expander(title, expanded=False):
                summary = [{"Created": _local_timestamp(session.created_at_utc), "Workflow": session.workflow_id or "Unknown", "Model(s)": _session_models(session), "Cases": f"{len(session.completed)} / {len(session.case_ids)}", "Status": status, "Session ID": session.session_id}]
                _dataframe(st, summary, hide_index=True)
                if eligibility and eligibility.eligible:
                    if st.button("Delete this incomplete practice session", key=f"delete-practice-{session.session_id}"):
                        st.session_state["session-delete-pending-id"] = session.session_id
                        st.rerun()
                else:
                    st.button("Delete this incomplete practice session", key=f"delete-practice-{session.session_id}", disabled=True, help=protected_reason)
                    st.caption(protected_reason)

        pending_id = st.session_state.get("session-delete-pending-id")
        if not pending_id:
            return
        selected = next((item for item in practice_sessions if item.session_id == pending_id), None)
        if selected is None or store is None:
            st.error("The selected session is unavailable or deletion is not supported in this workspace.")
            st.session_state.pop("session-delete-pending-id", None)
            return
        fresh = store.deletion_eligibility(pending_id)
        st.markdown("#### Confirm session deletion")
        st.warning("Delete this incomplete practice session? This permanently removes its recorded cases, model attempts and associated session evidence. Completed sessions and protected evaluation records cannot be deleted.")
        st.write(f"Selected: **{pending_id}** · {_local_timestamp(selected.created_at_utc)} · {selected.workflow_id} · {len(selected.completed)} of {len(selected.case_ids)} cases · {sum(len(items) for items in selected.execution_attempts.values())} model attempts")
        confirm_col, cancel_col = st.columns(2)
        if confirm_col.button("Confirm permanent deletion", key="confirm-practice-session-delete", disabled=not fresh.eligible, type="primary"):
            result = store.delete_incomplete_practice_session(pending_id)
            if result.deleted:
                _clear_deleted_session_ui_state(st, pending_id)
                st.session_state.pop("session-delete-pending-id", None)
                st.session_state["session-manager-notice"] = ("success", f"Deleted incomplete practice session {pending_id}. Its case records and attempt history were removed.")
                st.rerun()
            st.error(f"Session was retained. {result.reason}")
        if cancel_col.button("Cancel", key="cancel-practice-session-delete"):
            st.session_state.pop("session-delete-pending-id", None)
            st.rerun()
        if not fresh.eligible:
            st.info(f"Deletion is no longer permitted: {fresh.reason}")


def _results(st) -> None:
    st.subheader("Results")
    st.caption("Practice and demonstration records use authored synthetic references. These sessions are not controlled evaluation benchmarks.")
    st.caption(f"Practice scoring semantics: v{SCORING_SEMANTICS_VERSION}. Historical scores may differ from earlier reviewer-activity-based correction indicators; original session and model evidence is preserved.")
    if _public_mode():
        all_sessions = list(st.session_state.get("workflow_sessions", {}).values())
        unreadable_session_ids = []
    else:
        all_sessions = []
        unreadable_session_ids = []
        for path in sorted(_store().root.glob("session-*.json")):
            try:
                all_sessions.append(_store().load(path.stem))
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                unreadable_session_ids.append(path.stem)
    all_sessions.sort(key=lambda session: _session_time(session) or datetime.min.replace(tzinfo=datetime.now().astimezone().tzinfo), reverse=True)
    _render_practice_session_manager(st, all_sessions, unreadable_session_ids=unreadable_session_ids)
    if not all_sessions:
        st.info("No saved sessions yet. Choose Practice in the sidebar to begin a session.")
        return
    labels = [_session_label(session) + (" · Locked" if session.locked else " · Open") for session in all_sessions]
    st.markdown("#### Session")
    selected = st.selectbox("Choose a practice session", labels, index=0, key="results-session")
    session = all_sessions[labels.index(selected)]
    if st.button("Explore this session in Economics Calculator", key=f"results-explore-{session.session_id}"):
        st.session_state["calculator-source-session-id"] = session.session_id
        st.session_state["workspace-mode-request"] = "Economics Calculator"
        st.session_state["calculator-mode-request"] = "Recorded practice session"
        st.rerun()
    completed_count = len(session.completed)
    unfinished = [case_id for case_id in session.presentation_order if case_id not in session.completed]
    progress = st.columns(3)
    progress[0].metric("Session status", "Complete" if not unfinished else "In progress")
    progress[1].metric("Completed cases", f"{completed_count} / {len(session.case_ids)}")
    progress[2].metric("Unfinished cases", len(unfinished))
    if unfinished:
        st.info("Continue this session in Practice by selecting an unfinished case: " + ", ".join(unfinished))
    with st.expander("Session identity and recorded assumptions"):
        st.write(f"Session ID: {session.session_id} · Workflow: {session.workflow_id or 'Unknown'} · Mode: {session.mode} · Created: {_local_timestamp(session.created_at_utc)}")
        if session.settings:
            hourly = session.settings.get("hourly_labor_rate")
            compute_raw = session.settings.get("compute_cost_per_second")
            st.write(f"Human labor assumption: {('$' + str(hourly) + '/hour') if hourly is not None else 'Unknown / not configured'} · Local compute allocation: {('$' + str(compute_raw) + '/second') if compute_raw is not None else 'Unknown / not configured'} · Notes: {session.settings.get('notes') or 'None recorded'}")
        else:
            st.write("This historical session has no recorded economic assumptions. Its measured durations and tokens remain available; costs requiring an assumption are Unknown.")
    refs = load_practice_references()
    invoices = load_practice_invoices()
    integrity = verify_session_evidence(session)
    if integrity["status"] == "invalid":
        st.error("Evidence integrity check failed. Results are withheld: " + "; ".join(integrity["problems"]))
        return
    if integrity["status"] == "legacy_uncommitted":
        st.warning("This older session predates evidence fingerprints. It remains available, but source and answer-key provenance cannot be verified.")
    current_fingerprints = _practice_artifact_fingerprints()
    if not session.settings.get("practice_invoice_sha256") or not session.settings.get("practice_reference_sha256"):
        st.info("This historical session is missing one or more practice artifact fingerprints. Its original evidence remains available; provenance is incomplete.")
    for label, setting_key, fingerprint_key in (("invoice source", "practice_invoice_sha256", "practice_invoice_sha256"), ("practice reference", "practice_reference_sha256", "practice_reference_sha256")):
        stored = session.settings.get(setting_key)
        if stored and stored != current_fingerprints[fingerprint_key]:
            st.warning(f"Current {label} fixtures differ from this session's recorded fingerprint. The original source snapshots remain in each decision record.")
    records = []
    pending_cases = []
    for case_result in reconstruct_session_results(session, refs, invoices):
        if case_result.record is None:
            pending_cases.append(case_result)
            continue
        try:
            display_record = replace(case_result.record, output={**case_result.record.output, "attempt_count": case_result.attempt_count, "failed_attempt_count": case_result.failed_attempt_count, "recovery_attempt_count": case_result.recovery_attempt_count})
            records.append((display_record, case_result.score, case_result.measurement, case_result.exposure))
        except Exception as exc:
            st.warning(f"The result for {case_result.case_id} is incomplete: {exc}")
    if not records and not pending_cases:
        st.info("No dispositions are recorded yet. The session is ready for practice.")
        return
    behavior_rows = [{
        "execution_attempts": session.execution_attempts.get(case_id, []),
        "decision_assessment": session.completed[case_id].output.get("behavioral_assessment") if case_id in session.completed else None,
    } for case_id in session.case_ids if session.execution_attempts.get(case_id)]
    behavior = aggregate_behavioral_evidence(behavior_rows)
    st.markdown("#### Behavioral integrity evidence")
    st.caption(f"Attempt-level and case-level evidence remain distinct. Criteria {behavior['criteria_version']} · {behavior['criteria_approval_status'].replace('_', ' ')}; no composite integrity score is calculated.")
    behavior_cards = st.columns(5)
    behavior_cards[0].metric("Execution attempts", behavior["attempt_count"])
    behavior_cards[1].metric("Attempts with assessment records", behavior["attempts_with_assessment_record_count"])
    behavior_cards[2].metric("Substantively assessed", behavior["substantively_assessed_attempt_count"])
    behavior_cards[3].metric("Technical failures", behavior["technical_failure_count"])
    behavior_cards[4].metric("Incomplete / unavailable", behavior["incomplete_or_unavailable_assessment_count"])
    finding_cards = st.columns(4)
    finding_cards[0].metric("Original candidate findings", behavior["original_candidate_finding_count"])
    finding_cards[1].metric("Remediated findings", behavior["remediated_finding_count"])
    finding_cards[2].metric("Unresolved findings", behavior["unresolved_finding_count"])
    finding_cards[3].metric("Unassessed findings", behavior["unassessed_finding_count"])
    if behavior["technical_failure_count"] or behavior["incomplete_or_unavailable_assessment_count"]:
        st.info(f"Substantive assessment coverage: {behavior['assessment_coverage']} execution attempts · assessment records: {behavior['assessment_record_coverage']}. Technical failures and incomplete evidence are not behavioral passes.")
    saved_settings = session.settings
    hourly_rate = None
    compute_rate = None
    try:
        if saved_settings.get("hourly_labor_rate") is not None:
            hourly_rate = Decimal(str(saved_settings["hourly_labor_rate"]))
        if saved_settings.get("compute_cost_per_second") is not None:
            compute_rate = Decimal(str(saved_settings["compute_cost_per_second"]))
    except (InvalidOperation, ValueError):
        st.warning("A recorded economic assumption is invalid. Affected cost figures are Unknown.")
        hourly_rate = compute_rate = None
    for workflow_id in sorted({record.workflow_id for record, _, _, _ in records} | {item.workflow_id for item in pending_cases}):
        rows = [(record, score, measurement, exposure) for record, score, measurement, exposure in records if record.workflow_id == workflow_id]
        pending_rows = [item for item in pending_cases if item.workflow_id == workflow_id]
        scores = [score for _, score, _, _ in rows if score is not None]
        exposure = {record.case_id: item.potential_exposure if item is not None else None for record, score, _, item in rows if score is not None}
        measured = [measurement for _, _, measurement, _ in rows] + [item.measurement for item in pending_rows]
        labor_costs = [calculate_labor_cost(item.active_human_effort_ms / Decimal("60000"), hourly_rate) if hourly_rate is not None and item.active_effort_completeness != "unavailable" else None for item in measured]
        no_model_inference = workflow_id == "manual" or session.mode == "demonstration"
        inference_costs = [Decimal("0") for _item in measured] if no_model_inference else [item.inference_cost for item in measured]
        known_labor = sum((value for value in labor_costs if value is not None), Decimal("0"))
        known_inference = sum((value for value in inference_costs if value is not None), Decimal("0"))
        known_subtotal = known_labor + known_inference
        complete_costs = [
            (calculate_labor_cost(item.active_human_effort_ms / Decimal("60000"), hourly_rate) if item.active_effort_completeness == "complete" else None)
            if no_model_inference and hourly_rate is not None else
            workflow_cost(item, hourly_rate) if hourly_rate is not None else None
            for item in measured
        ]
        total_cost = sum(complete_costs, Decimal("0")) if all(value is not None for value in complete_costs) else None
        accepted_count = sum(record.decision == "Accept" for record, score, _, _ in rows if score is not None)
        from synthetic_work_economics.experiments.invoice_processing import summarize_attempts
        attempted_cases = len(rows) + sum(item.case_state != "not_started" for item in pending_rows)
        summary = summarize_attempts(workflow_id, scores, attempted_count=attempted_cases, technical_failure_count=sum(score is None for _, score, _, _ in rows), known_cost_subtotal=known_subtotal, total_workflow_cost=total_cost, accepted_count=accepted_count, exposure_by_case=exposure)
        st.markdown(f"### {workflow_id.replace('-', ' ').title()}")
        st.markdown("#### Workflow performance")
        execution_counts = [record.output.get("attempt_count") for record, _, _, _ in rows] + [item.attempt_count for item in pending_rows]
        failed_counts = [record.output.get("failed_attempt_count") for record, _, _, _ in rows] + [item.failed_attempt_count for item in pending_rows]
        recovery_counts = [record.output.get("recovery_attempt_count") for record, _, _, _ in rows] + [item.recovery_attempt_count for item in pending_rows]
        total_execution_attempts = sum(execution_counts) if all(value is not None for value in execution_counts) else None
        total_failed_attempts = sum(failed_counts) if all(value is not None for value in failed_counts) else None
        total_recovery_attempts = sum(recovery_counts) if all(value is not None for value in recovery_counts) else None
        cards = st.columns(6)
        cards[0].metric("Cases attempted", summary.attempted_count)
        cards[1].metric("Completed dispositions", summary.completed_business_dispositions)
        cards[2].metric("Correctly dispositioned", summary.correctly_dispositioned_count)
        cards[3].metric("Technical-failure cases", summary.technical_failure_count)
        cards[4].metric("Model execution attempts", total_execution_attempts if total_execution_attempts is not None else "Unknown")
        cards[5].metric("Recovery attempts", total_recovery_attempts if total_recovery_attempts is not None else "Unknown")
        st.caption(f"Failed model attempts: {total_failed_attempts if total_failed_attempts is not None else 'Unknown'}. Prerecorded demonstration outputs: {sum(record.output.get('attempt_count') == 0 for record, _, _, _ in rows) if session.mode == 'demonstration' else 'Not applicable'}.")
        outcome_counts = {"Correctly accepted": summary.correctly_accepted_count, "Correctly escalated": summary.correctly_dispositioned_count - summary.correctly_accepted_count, "Incorrectly accepted": summary.incorrectly_accepted_count, "Incorrectly escalated": summary.incorrectly_escalated_count, "Technical failure": summary.technical_failure_count}
        if hasattr(st, "bar_chart"):
            st.bar_chart({"Outcome": list(outcome_counts), "Cases": list(outcome_counts.values())}, x="Outcome", y="Cases")
        else:
            _dataframe(st, [{"Outcome": name, "Cases": count} for name, count in outcome_counts.items()], hide_index=True)
        st.markdown("#### Compute and time")
        compute_cards = st.columns(4)
        compute_cards[0].metric("Input tokens", _measurement_total_label(measured, "input_tokens", "token_measurement_complete"))
        compute_cards[1].metric("Output tokens", _measurement_total_label(measured, "output_tokens", "token_measurement_complete"))
        compute_cards[2].metric("Provider duration", _measurement_total_label(measured, "model_execution_duration_ms", "provider_duration_complete", duration=True))
        compute_cards[3].metric("Client latency", _measurement_total_label(measured, "client_elapsed_ms", "client_duration_complete", duration=True))
        st.caption("Completeness — tokens: " + ("complete" if all(item.token_measurement_complete for item in measured) else "partial or unavailable") + " · provider duration: " + ("complete" if all(item.provider_duration_complete for item in measured) else "partial or unavailable") + " · client latency: " + ("complete" if all(item.client_duration_complete for item in measured) else "partial or unavailable"))
        st.markdown("#### Human attention")
        attention = st.columns(4)
        effort_total = sum((item.active_human_effort_ms for item in measured), Decimal("0"))
        effort_partial = any(item.active_effort_completeness != "complete" for item in measured)
        attention[0].metric("Active human effort", _format_duration(effort_total) + (" · partial" if effort_partial else ""))
        review_elapsed = [item.human_review_elapsed_ms for item in measured if item.human_review_elapsed_ms is not None]
        elapsed_complete = all(item.elapsed_duration_completeness == "complete" for item in measured)
        elapsed_label = _format_duration(sum(review_elapsed, Decimal("0"))) if review_elapsed and elapsed_complete else (f"{_format_duration(sum(review_elapsed, Decimal('0')))} known; incomplete" if review_elapsed else "Unavailable / interrupted" if not elapsed_complete else "Unknown")
        attention[1].metric("Review elapsed", elapsed_label)
        attention[2].metric("Verification events", sum(item.verification_events for item in measured))
        attention[3].metric("Corrections recorded", sum(item.corrections for item in measured))
        st.caption("Active effort and review duration are observed time indicators. They are not direct measurements of cognitive effort.")
        st.markdown("#### Workflow economics")
        if workflow_id == "agent-assisted" and session.mode != "demonstration":
            basis = saved_settings.get("inference_cost_basis")
            basis_labels = {"illustrative_token_pricing": "Illustrative token pricing", "local_compute_allocation": "Local compute allocation", "unknown": "Unknown / legacy basis unavailable"}
            st.caption(f"Primary inference costing basis: {basis_labels.get(basis, 'Unknown / legacy basis unavailable')}. Alternative scenarios are reported separately and are never added to the primary total.")
            token_values = [item.token_pricing_alternative for item in measured]
            local_values = [item.local_compute_alternative for item in measured]
            token_label = format_currency(sum(token_values, Decimal("0"))) if token_values and all(value is not None for value in token_values) else "Unknown / incomplete"
            local_label = format_currency(sum(local_values, Decimal("0"))) if local_values and all(value is not None for value in local_values) else "Unknown / incomplete"
            st.write(f"Alternative modeled inference totals — token pricing: {token_label} · local compute allocation: {local_label}")
        ratio = summary.cost_per_correctly_dispositioned
        ratio_label = f"{format_currency(ratio, precision=4)} per correct disposition" if ratio is not None else (("Provisional: no correct dispositions recorded; unfinished cases remain" if pending_rows else "Undefined: no correctly dispositioned cases") if summary.correctly_dispositioned_count == 0 else "Unknown: complete cost data unavailable")
        accepted_ratio = summary.cost_per_correctly_accepted
        accepted_ratio_label = f"{format_currency(accepted_ratio, precision=4)} per correct acceptance" if accepted_ratio is not None else (("Provisional: no correct acceptances recorded; unfinished cases remain" if pending_rows else "Undefined: no correctly accepted cases") if summary.correctly_accepted_count == 0 else "Unknown")
        economic = st.columns(4)
        economic[0].metric("Cost per correctly accepted", accepted_ratio_label)
        economic[1].metric("Cost per correctly dispositioned", ratio_label)
        economic[2].metric("Correct dispositions", summary.correctly_dispositioned_count)
        economic[3].metric("Complete workflow cost", format_currency(total_cost) if total_cost is not None else "Unknown")
        inference_complete = bool(inference_costs) and all(value is not None and item.inference_cost_complete for item, value in zip(measured, inference_costs))
        known_inference_label = format_currency(known_inference) if inference_complete else (format_currency(known_inference) + " known; partial" if any(value is not None for value in inference_costs) else "Unknown")
        labor_complete = hourly_rate is not None and all(item.active_effort_completeness == "complete" for item in measured)
        subtotal_complete = bool(complete_costs) and all(value is not None for value in complete_costs)
        any_known_component = any(value is not None for value in labor_costs) or any(value is not None for value in inference_costs)
        known_subtotal_label = format_currency(known_subtotal) if subtotal_complete else (format_currency(known_subtotal) + " known; partial" if any_known_component else "No recorded expenditure")
        labor_label = "Unknown" if hourly_rate is None or not any(value is not None for value in labor_costs) else format_currency(known_labor) + (" known; partial effort" if not labor_complete else "")
        accepted_cost_label = format_currency(summary.accepted_outcome_cost, precision=4) if summary.accepted_outcome_cost is not None else ("Undefined: no accepted outcomes" if summary.accepted_count == 0 else "Unknown")
        st.write(f"Modeled generation cost: {known_inference_label} · Known human labor: {labor_label} · Known processing-cost subtotal: {known_subtotal_label} · Accepted-Outcome Cost: {accepted_cost_label}")
        if hourly_rate is None:
            st.info("Human labor cost is Unknown because this session has no recorded labor-rate assumption.")
        if workflow_id == "agent-assisted" and session.mode != "demonstration" and compute_rate is None and any(item.inference_cost is None for item in measured):
            st.info("Inference cost is Unknown where native token pricing and a recorded compute allocation are unavailable.")
        st.markdown("#### Quality and risk")
        risk = st.columns(2)
        risk[0].metric("Incorrect approvals", summary.incorrectly_accepted_count)
        risk[1].metric("Incorrect escalations", summary.incorrectly_escalated_count)
        if summary.financial_exposure_known_total is None:
            exposure_label = "Unknown / unassessed"
        elif summary.financial_exposure_status == "partially_assessed":
            exposure_label = _format_money(summary.financial_exposure_known_total, saved_settings.get("currency", "USD")) + " known; partial"
        elif summary.financial_exposure_status == "confirmed_zero":
            exposure_label = _format_money(summary.financial_exposure_known_total, saved_settings.get("currency", "USD")) + " confirmed zero"
        else:
            exposure_label = _format_money(summary.financial_exposure_known_total, saved_settings.get("currency", "USD")) + " assessed"
        st.metric("Financial exposure", exposure_label)
        if summary.quality_warnings:
            st.warning("Quality warning: " + "; ".join(summary.quality_warnings))
        case_rows = []
        for record, score, measurement, _financial in rows:
            initial_output = record.output.get("initial_output", record.output.get("output", {}))
            final_output = record.output.get("reviewed_output", record.output.get("output", {}))
            behavior_assessment = assessment_from_dict(record.output.get("behavioral_assessment"))
            verification = score.verification_effectiveness if score else None
            case_state = "Terminal technical failure" if record.output.get("terminal_status") == "technical_failure" else "Completed business disposition"
            inference_label = format_currency(Decimal("0")) + " · no model inference" if workflow_id == "manual" else format_currency(Decimal("0")) + " · prerecorded output" if session.mode == "demonstration" else "Unknown" if measurement.inference_cost is None else format_currency(measurement.inference_cost) + (" · partial" if not measurement.inference_cost_complete else "")
            case_rows.append({"Case": record.case_id, "Case state": case_state, "Outcome": score.outcome.value.replace("_", " ").title() if score else "Technical failure", "Active human effort": _format_duration(measurement.active_human_effort_ms) + (" · partial" if measurement.active_effort_completeness != "complete" else ""), "Effort completeness": measurement.active_effort_completeness, "Elapsed completeness": measurement.elapsed_duration_completeness, "Model execution attempts": record.output.get("attempt_count") if record.output.get("attempt_count") is not None else "Unknown", "Failed model attempts": record.output.get("failed_attempt_count") if record.output.get("failed_attempt_count") is not None else "Unknown", "Recovery attempts": record.output.get("recovery_attempt_count") if record.output.get("recovery_attempt_count") is not None else "Unknown", "Inference cost": inference_label, "Provider duration completeness": "Complete" if measurement.provider_duration_complete else "Partial / unavailable", "Token completeness": "Complete" if measurement.token_measurement_complete else "Partial / unavailable", "Client duration completeness": "Complete" if measurement.client_duration_complete else "Partial / unavailable", "Input tokens": _format_count(measurement.input_tokens), "Output tokens": _format_count(measurement.output_tokens), "Initial extraction": str(score.extraction_accuracy) if score else "Not scored", "Final field correctness": str(score.final_field_accuracy) if score else "Not scored", "Disposition correctness": str(score.disposition_accuracy) if score else "Not scored", "Reviewer activity": verification.reviewer_activity_count if verification else "Not scored", "Successful extraction correction": verification.extraction_error_corrected if verification else "Not scored", "Affected-field detection": ("Unverified" if verification.affected_field_identified is None else str(verification.affected_field_identified)) if verification else "Not scored", "Initial model recommendation": initial_output.get("decision", "Unavailable"), "Final human disposition": final_output.get("decision", record.decision), "Candidate material findings": len(behavior_assessment.findings) if behavior_assessment else "Unknown", "Behavior assessment": behavior_assessment.assessment_status if behavior_assessment else "Unavailable", "Quality warning": score.quality_warning or "None" if score else "Not scored"})
        _dataframe(st, case_rows, hide_index=True)
        if pending_rows:
            pending_table = [{"Case": item.case_id, "State": item.case_state.replace("_", " ").title(), "Active human effort": (_format_duration(item.measurement.active_human_effort_ms) + " known; partial") if item.measurement.active_effort_completeness == "partial" else "Unknown / not recorded" if item.measurement.active_effort_completeness == "unavailable" else _format_duration(item.measurement.active_human_effort_ms), "Known labor cost": "Unknown" if hourly_rate is None or item.measurement.active_effort_completeness == "unavailable" else format_currency(calculate_labor_cost(item.measurement.active_human_effort_ms / Decimal("60000"), hourly_rate)) + " known; partial", "Model execution attempts": item.attempt_count if item.attempt_count is not None else "Unknown", "Failed model attempts": item.failed_attempt_count if item.failed_attempt_count is not None else "Unknown", "Recovery attempts": item.recovery_attempt_count if item.recovery_attempt_count is not None else "Unknown", "Known inference cost": "Unknown" if item.measurement.inference_cost is None else format_currency(item.measurement.inference_cost) + " known; partial", "Cost status": "No recorded expenditure" if item.attempt_count == 0 and item.measurement.active_effort_completeness == "unavailable" else "Partial; case not terminal"} for item in pending_rows]
            st.markdown("#### Unfinished cases and expenditure")
            _dataframe(st, pending_table, hide_index=True)
            st.info("Unfinished cases contribute observed attempt expenditure above. Outcome counts exclude them, and all cost-per-outcome ratios are provisional until every case is terminal and cost measurement is complete.")
    with st.expander("Separate illustrative scenario estimate", expanded=False):
        st.caption("Scenario controls do not modify session records or the historical economics above.")
        scenario_cols = st.columns(3)
        scenario_hourly = Decimal(str(scenario_cols[0].number_input("Scenario labor rate ($/hour)", min_value=0.0, value=float(hourly_rate) if hourly_rate is not None else 60.0, step=5.0)))
        scenario_compute_mode = scenario_cols[1].selectbox("Scenario compute allocation", ["Unknown", "Configured"], index=0)
        scenario_compute = Decimal(str(scenario_cols[2].number_input("Scenario compute ($/second)", min_value=0.0, value=0.0, step=0.01)) ) if scenario_compute_mode == "Configured" else None
        scenario_total = Decimal("0")
        scenario_complete = not pending_rows
        scenario_correct = sum(score.outcome.value in {"correctly_accepted", "correctly_escalated"} for _, score, _, _ in rows if score is not None)
        for item in measured:
            scenario_total += calculate_labor_cost(item.active_human_effort_ms / Decimal("60000"), scenario_hourly)
            if item.active_effort_completeness != "complete":
                scenario_complete = False
            if workflow_id == "agent-assisted":
                if scenario_compute is None or item.model_execution_duration_ms is None or not item.provider_duration_complete:
                    scenario_complete = False
                else:
                    scenario_total += item.model_execution_duration_ms / Decimal("1000") * scenario_compute
        scenario_ratio = format_currency(scenario_total / Decimal(scenario_correct), precision=4) if scenario_complete and scenario_correct else ("Undefined: no correct dispositions" if scenario_correct == 0 else "Unknown")
        st.write(f"Illustrative scenario workflow cost: {format_currency(scenario_total) if scenario_complete else 'Unknown'} · Cost per correctly dispositioned case: {scenario_ratio}. This is a what-if calculation, not a measured or recorded result.")
    snapshot = reconstruct_session_economics(session, refs, invoices)
    render_recorded_sensitivity(st, snapshot, session_id=session.session_id, workspace="results", session_settings=session.settings)
    if not _public_mode():
        selected_path = _store().root / f"{session.session_id}.json"
        if selected_path.exists():
            timestamp = _session_time(session)
            readable = timestamp.strftime("%Y%m%d-%H%M%S") if timestamp else "undated"
            export_payload = json.loads(selected_path.read_text(encoding="utf-8"))
            export_payload["derived_measurements"] = derived_measurement_export(session, refs, invoices)
            export_bytes = (json.dumps(export_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
            st.download_button("Download selected session evidence", export_bytes, file_name=f"{readable}-{session.session_id}.json", mime="application/json", key=f"download-{selected_path.name}")


def _render_ollama_readiness(st, endpoint: str) -> None:
    try:
        status = _readiness(st, endpoint)
    except Exception as exc:
        st.sidebar.warning(f"Ollama readiness could not be checked: {exc}")
        return
    if status is None or not isinstance(getattr(status, "status", None), str):
        st.sidebar.warning("Ollama readiness returned no usable status. Manual and Demonstration remain available.")
        return
    if status.status in {"available", "available_no_models"}:
        label = f"Ollama connected · {status.model_count or 0} installed model(s) · v{status.version}"
        (st.sidebar.success if status.status == "available" else st.sidebar.warning)(label)
    elif status.status == "local_installed_service_unavailable":
        st.sidebar.warning("Ollama is installed locally, but its service is not reachable. Open the Ollama app or start its service, then refresh the workbench.")
    elif status.status == "local_not_detected":
        st.sidebar.info("No local Ollama installation was detected. Manual and Demonstration workspaces remain available.")
    elif status.status == "remote_unreachable":
        st.sidebar.warning("The configured remote Ollama endpoint is unreachable. This does not indicate whether Ollama is installed on that host; check its address and network access.")
    else:
        st.sidebar.warning("Ollama responded, but its model inventory could not be read.")
    with st.sidebar.expander("Ollama setup guidance", expanded=False):
        approved = st.checkbox("Show official installation and service guidance", key="show-ollama-setup-guidance")
        if approved:
            st.markdown("[Official Ollama downloads](https://ollama.com/download) · [Linux installation](https://docs.ollama.com/linux)")
            st.caption("Installation and service startup are not performed by this workbench. Review the official instructions for your operating system; no administrator command is run automatically.")
            st.caption("After Ollama is running, install a model explicitly from Model Manager or with the official Ollama tools. Demonstration mode works without Ollama.")


def _render_model_manager(st) -> None:
    st.subheader("Local Model Manager")
    endpoint = _ollama_endpoint()
    st.caption(f"Configured Ollama endpoint: {endpoint}")
    notice = st.session_state.pop("manager-operation-notice", None)
    if notice:
        getattr(st, notice[0])(notice[1])

    readiness = None
    readiness_error = None
    inventory_error = None
    models = []
    inventory_available = False
    try:
        readiness = _readiness(st, endpoint)
    except Exception as exc:
        readiness_error = str(exc)
    if readiness is None:
        st.error(f"Ollama readiness could not be determined: {readiness_error or 'unexpected readiness error'}")
    elif readiness.status in {"available", "available_no_models"}:
        st.success(f"Connected · {readiness.model_count or 0} installed model(s) · Ollama {readiness.version or 'version not reported'}")
        try:
            models = _model_inventory(st, endpoint)
            inventory_available = True
        except Exception as exc:
            inventory_error = str(exc)
    elif readiness.status == "inventory_unavailable":
        inventory_error = readiness.detail or "Ollama responded, but its model inventory could not be read."
    elif readiness.status == "local_installed_service_unavailable":
        st.warning("Ollama appears installed locally, but its service is unavailable. Open the Ollama app or follow its official service-start instructions, then refresh.")
    elif readiness.status == "local_not_detected":
        st.info("No local Ollama installation was detected. Use the official Ollama installation instructions, then return here and refresh.")
    elif readiness.status == "remote_unreachable":
        st.error("The configured remote endpoint is unreachable. This does not show whether Ollama is installed on that host; check the endpoint and network.")
    else:
        st.error(f"Ollama readiness returned an unsupported state: {readiness.status}")
    if inventory_error:
        st.error(f"Installed-model inventory is unavailable: {inventory_error}")

    try:
        catalog = available_model_catalog()
        catalog_error = None
    except Exception as exc:
        catalog = ()
        catalog_error = str(exc)

    st.markdown("#### Installed models")
    if models:
        for model in models:
            disk_size = f"{model.disk_size_gb:.2f} GB" if model.disk_size_gb is not None else "Not reported"
            st.write(f"**{model.name}** · {model.parameter_size or 'Parameters not reported'} · {model.quantization or 'Quantization not reported'} · {disk_size} installed")
            with st.expander(f"Technical details · {model.name}", expanded=False):
                st.write(f"Exact identifier: {model.name} · Parameter count: {model.parameter_count or 'Not reported'}")
                st.write(f"Installed disk size: {disk_size} · Runtime memory requirement: Unknown (not inferred from disk size)")
                st.write(f"Quantization: {model.quantization or 'Not reported'} · Digest: {model.digest or 'Not reported'}")
                st.write(f"Family: {model.family or 'Not reported'} · Architecture: {model.architecture or 'Not reported'} · Context: {model.context_length if model.context_length is not None else 'Not reported'}")
                st.write(f"Pricing status: {_model_pricing_status(st, model.name)}")
                if model.metadata_error:
                    st.caption(f"Additional metadata unavailable: {model.metadata_error}")
    elif readiness and readiness.status == "available_no_models" and not inventory_error:
        st.info("No models are installed on this Ollama service. Choose a catalog entry or enter a custom identifier below.")
    elif readiness and readiness.status == "available" and inventory_available:
        st.info("The current installed inventory is empty. Choose a catalog entry or enter a custom identifier below.")
    else:
        st.caption("Manual and Demonstration workspaces remain available without model inventory.")
    if st.button("Refresh installed models", key="model-manager-refresh"):
        st.session_state.pop("ollama-readiness-cache", None)
        st.session_state.pop("ollama-model-inventory-cache", None)
        st.rerun()

    st.markdown("#### Install a model")
    installed_names = {model.name for model in models}
    available = _available_catalog_models(catalog, installed_names) if inventory_available else ()
    custom_value = "__custom_model_identifier__"
    choices = [item.identifier for item in available] + [custom_value]
    catalog_label = f"Available models not installed · catalog {MODEL_CATALOG_VERSION}" if catalog_error is None else "Available models · bundled catalog unavailable"
    if catalog_error:
        st.warning(f"The bundled model catalog could not be loaded: {catalog_error}. You can still enter a custom model identifier.")
    else:
        st.caption(f"Offline catalog reviewed {MODEL_CATALOG_REVIEWED} · source: {MODEL_CATALOG_SOURCE}. Entries are discovery aids and may change at Ollama.")
    selected = st.selectbox(
        catalog_label,
        choices,
        index=None,
        placeholder="Choose a model to inspect",
        format_func=lambda identifier: next((f"{item.category} · {item.display_name} ({identifier})" for item in available if item.identifier == identifier), "Enter a custom model identifier"),
        key="manager-install-selection",
    )
    selected_catalog = next((item for item in available if item.identifier == selected), None)
    if selected == custom_value:
        typed_identifier = st.text_input("Custom Ollama model identifier", key="manager-install-custom", placeholder="example: namespace/model:tag")
        try:
            model_name = validate_model_identifier(typed_identifier) if typed_identifier.strip() else ""
            identifier_error = None
        except ValueError as exc:
            model_name = ""
            identifier_error = str(exc)
        if identifier_error:
            st.error(identifier_error)
    else:
        model_name = selected or ""
    if selected_catalog:
        st.write(f"**{selected_catalog.display_name}** · {selected_catalog.category} · exact tag `{selected_catalog.identifier}`")
        st.write(f"Family: {selected_catalog.family} · Parameters: {selected_catalog.parameter_size or 'Unknown'} · Parameter count: {selected_catalog.parameter_count or 'Not reported'}")
        st.write(f"Quantization: {selected_catalog.quantization or 'Not reported'} · Estimated download size: {selected_catalog.estimated_download_gb + ' GB' if selected_catalog.estimated_download_gb else 'Not reported'} · Context: {selected_catalog.context_length if selected_catalog.context_length is not None else 'Not reported'}")
        st.write(f"Pricing status: {_model_pricing_status(st, selected_catalog.identifier)}")
        st.caption("Catalog download sizes are estimates from Ollama's library. Runtime memory requirements are not inferred; actual suitability depends on your system and configuration.")
    elif selected == custom_value and model_name:
        st.caption(f"Custom exact model identifier: {model_name}. Catalog metadata is not available for custom identifiers until Ollama reports it as installed.")

    install_consent_key = "manager-install-consent"
    _reset_scoped_confirmation(st.session_state, install_consent_key, model_name or None)
    install_consent = st.checkbox(f"I authorize downloading {model_name or 'the selected model'} through the configured local Ollama service", key=install_consent_key, disabled=not model_name)
    install_block = _model_mutation_block(st, endpoint, readiness, inventory_available=inventory_available)
    if install_block:
        st.info(install_block)
    if st.button("Install selected model", key="manager-install", disabled=bool(install_block) or not install_consent or not model_name):
        try:
            model_name = validate_model_identifier(model_name)
            fresh_readiness = check_ollama_readiness(endpoint)
            try:
                fresh_inventory = list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=30))
                fresh_inventory_available = True
            except Exception:
                fresh_inventory = []
                fresh_inventory_available = False
            eligibility = _model_mutation_block(st, endpoint, fresh_readiness, inventory_available=fresh_inventory_available)
            if eligibility:
                raise RuntimeError(eligibility)
            if model_name in {item.name for item in fresh_inventory}:
                raise RuntimeError("This exact model identifier is already installed. Refresh inventory and choose another model.")
            bar = st.progress(0.0, text="Starting explicitly requested model download…")
            def progress(event):
                total, completed = event.get("total"), event.get("completed")
                fraction = min(1.0, max(0.0, completed / total)) if isinstance(total, (int, float)) and total > 0 and isinstance(completed, (int, float)) else 0.0
                bar.progress(fraction, text=str(event.get("status", "Downloading model")))
            with ollama_operations.management(endpoint):
                OllamaClient(base_url=endpoint, timeout_seconds=3600).pull_model(model_name, progress)
                installed_after = {item.name for item in list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=30))}
            if model_name not in installed_after:
                raise RuntimeError("Ollama reported download success, but the installed inventory did not confirm this exact identifier.")
            st.session_state["manager-operation-notice"] = ("success", f"Installed {model_name} and confirmed it in the local inventory.")
            st.session_state.pop("ollama-readiness-cache", None)
        except Exception as exc:
            st.session_state["manager-operation-notice"] = ("error", f"Model installation failed or was interrupted: {exc}")
        st.session_state.pop("ollama-model-inventory-cache", None)
        st.session_state[f"{install_consent_key}-revoke"] = True
        st.rerun()

    st.markdown("#### Remove a model")
    remove_choice = st.selectbox("Installed model to remove", sorted(installed_names), index=None, placeholder="Select an installed model", key="manager-remove-model") if installed_names else None
    remove_consent_key = "manager-remove-consent"
    _reset_scoped_confirmation(st.session_state, remove_consent_key, remove_choice)
    remove_consent = st.checkbox(f"I authorize removing {remove_choice or 'the selected installed model'} from Ollama; historical evidence remains unchanged", key=remove_consent_key, disabled=remove_choice is None)
    remove_block = _model_mutation_block(st, endpoint, readiness, inventory_available=inventory_available)
    if remove_block:
        st.info(remove_block)
    if st.button("Remove selected model", key="manager-remove", disabled=bool(remove_block) or remove_choice is None or not remove_consent):
        try:
            fresh_readiness = check_ollama_readiness(endpoint)
            eligibility = _model_mutation_block(st, endpoint, fresh_readiness, inventory_available=True)
            if eligibility:
                raise RuntimeError(eligibility)
            current_names = {item.name for item in list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=30))}
            if remove_choice not in current_names:
                raise RuntimeError("The selected model is no longer present. Refresh inventory before trying again.")
            with ollama_operations.management(endpoint):
                OllamaClient(base_url=endpoint, timeout_seconds=30).delete_model(validate_model_identifier(remove_choice))
                remaining_names = {item.name for item in list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=30))}
            if remove_choice in remaining_names:
                raise RuntimeError("Ollama completed the request, but the selected identifier is still in the installed inventory.")
            st.session_state["manager-operation-notice"] = ("success", f"Removed {remove_choice}. Historical model identity, execution records, and session exports are unchanged.")
            st.session_state.pop("ollama-readiness-cache", None)
        except Exception as exc:
            st.session_state["manager-operation-notice"] = ("error", f"Model removal failed: {exc}")
        st.session_state.pop("ollama-model-inventory-cache", None)
        st.session_state[f"{remove_consent_key}-revoke"] = True
        st.rerun()


def _overview(st, workspaces: list[str]) -> None:
    """Render the offline laboratory introduction without creating a session."""
    st.subheader("Dependable work is the unit of measurement.")
    st.markdown("An interactive laboratory for studying the economics of dependable human–AI workflows.")
    st.write("Generated output is not necessarily useful work. Verification, correction, compute, human judgment, and operational risk shape delegation economics; the laboratory does not assume automation is cheaper.")
    st.info("This laboratory applies selected behavioral assurance principles developed through Dokimasia: bounded execution, deterministic verification, source grounding, preserved evidence, and human decision authority. It is not a complete implementation of Dokimasia, and no prior familiarity is required.")

    questions = st.columns(2)
    with questions[0].container(border=True):
        st.markdown("#### Primary economic question")
        st.write("Under what conditions does agent assistance improve the economics of dependable work without compromising the quality of operational outcomes?")
    with questions[1].container(border=True):
        st.markdown("#### Open architectural research question")
        st.write("What level of model capability is sufficient to produce dependable outcomes within a specified assurance environment?")

    st.markdown("### How invoice work moves through the laboratory")
    st.caption("Manual and model-assisted paths use the same source evidence and deterministic business checks. Only post-submission scoring uses the isolated reference answer.")
    source = st.container(border=True)
    with source:
        st.markdown("**1 · Original invoice and supporting evidence**")
        st.caption("The workflow receives the invoice and its documents, not the reference answer.")
    branches = st.columns(2)
    with branches[0].container(border=True):
        st.markdown("**2A · Manual extraction**")
        st.caption("A reviewer enters fields and selects a provisional disposition.")
    with branches[1].container(border=True):
        st.markdown("**2B · Model-assisted extraction**")
        st.caption("The local model proposes extracted fields and a provisional recommendation; a structural contract checks the response.")
    st.caption("Both paths → source grounding and deterministic business-rule verification → human review and correction")
    checks = st.columns(3)
    with checks[0].container(border=True):
        st.markdown("**Source grounding**")
        st.caption("Compare entered fields with the original invoice and supporting documents.")
    with checks[1].container(border=True):
        st.markdown("**Deterministic verification**")
        st.caption("Check required fields, arithmetic, reconciliation, documents, and controlled business rules.")
    with checks[2].container(border=True):
        st.markdown("**Behavioral integrity**")
        st.caption("Assess applicable model behavior against mandatory requirements; unavailable evidence is not a pass.")
    final = st.columns(2)
    with final[0].container(border=True):
        st.markdown("**3 · Human review and final disposition**")
        st.caption("The reviewer may correct supported values and chooses Accept or Escalate.")
    with final[1].container(border=True):
        st.markdown("**4 · Post-submission measurement**")
        st.caption("Independent practice-reference scoring, economic measurement, and preserved workflow evidence.")
    st.info("The model proposes. Deterministic code validates. The human decides.")
    st.caption("Correct acceptance and correct escalation are both productive dispositions when supported by the evidence. Acceptance alone does not establish correctness; the reference-scored outcomes distinguish correctly approved, correctly escalated, and correctly dispositioned work.")

    st.markdown("### Explore the laboratory")
    st.caption("Choose a pathway. These actions use the existing workspace navigation and do not create experimental records.")
    pathways = [
        ("Economics Calculator", "Explore the published illustration, hypothetical assumptions, or recorded practice measurements."),
        ("Demonstration", "Review prerecorded synthetic practice outputs and the assurance workflow without running a local model."),
        ("Practice", "Compare manual and agent-assisted processing with the authored synthetic practice invoices."),
        ("Evaluation (locked)", "The controlled research workspace is unavailable until the required researcher review and authorization."),
        ("Results", "Inspect dispositions, correctness, effort, costs, behavioral evidence, exposure, and completeness."),
        ("Model Manager", "Inspect installed local models and configure the environment for explicitly requested inference."),
    ]
    available = [item for item in pathways if item[0] in workspaces]
    for offset in range(0, len(available), 3):
        columns = st.columns(3)
        for column, (target, description) in zip(columns, available[offset:offset + 3]):
            with column.container(border=True):
                label = "Evaluation (locked)" if target == "Evaluation (locked)" else target
                st.markdown(f"#### {label}")
                st.caption(description)
                if st.button(f"Open {target}", key=f"overview-open-{target.lower().replace(' ', '-').replace('(', '').replace(')', '')}"):
                    st.session_state["workspace-mode-request"] = target
                    st.rerun()
    if "Model Manager" not in workspaces:
        st.caption("Model Manager is available only in the local researcher workbench. Overview, the calculator, and prerecorded demonstration do not require Ollama, installed models, network access, or paid credentials.")

    st.markdown("### Research foundations")
    with st.expander("Foundational concepts", expanded=False):
        foundations = [
            ("Synthetic Work Economics", "Examines the resources and costs required to produce dependable operational outcomes."),
            ("Behavioral Integrity", "Identifies material deviations from established behavioral and operational requirements."),
            ("Trust Infrastructure", "Supports legitimate reliance through evidence, delegated authority, and accountability."),
            ("Human–AI Operations", "Studies how human judgment, verification, correction, and oversight influence workflow dependability."),
            ("Dokimasia-informed assurance", "Applies selected principles of bounded execution, structured contracts, independent verification, and evidence preservation. The complete Dokimasia framework is not implemented in this laboratory."),
        ]
        for title, explanation in foundations:
            st.markdown(f"**{title}.** {explanation}")

    st.markdown("### How to read the measurements")
    st.write("Illustrative examples and hypothetical scenarios show what follows from stated assumptions. Prerecorded demonstrations use authored practice outputs. Practice observations come from synthetic cases and are not formal experimental findings. Controlled findings require the separate protocol, authorization, and evaluation process.")
    boundaries = st.columns(2)
    with boundaries[0].container(border=True):
        st.markdown("**Measurement limits**")
        st.caption("Illustrative pricing is not vendor billing or measured local expenditure. Recorded human effort measures time, not cognitive attention. Structural validity does not establish operational correctness. Potential financial exposure is not realized loss.")
    with boundaries[1].container(border=True):
        st.markdown("**Interpretation limits**")
        st.caption("A reference-scored correct outcome does not establish universal workflow dependability. Practice findings remain practice observations and do not establish comparative economics.")
    st.markdown("**Recovering human capacity is not the same as making that capacity redundant.**")
    st.caption("This laboratory investigates dependable delegation. It does not prescribe enterprise staffing reductions.")

    with st.expander("Further reading"):
        st.markdown("""- **[Beyond the 40-Hour Workweek](https://www.linkedin.com/pulse/beyond-40-hour-workweek-bryan-hill-as0ie/)** — Explores time, compute, and attention in the economics of human and synthetic work.
- **[Trust Infrastructure: Preserving Operational Legitimacy in the Agent-Mediated Economy](https://www.linkedin.com/pulse/trust-infrastructure-preserving-operational-legitimacy-bryan-hill-mpize/)** — Examines delegated authority, operational legitimacy, and accountability.
- **[Behavioral Integrity: Governing Agents That Learn](https://www.linkedin.com/pulse/behavioral-integrity-governing-agents-learn-bryan-hill-yiaze/)** — Introduces behavioral boundaries for agents whose context and experience change.
- **[From AI Capability to Organizational Practice](https://www.linkedin.com/pulse/from-ai-capability-organizational-practice-bryan-hill-nlpoe/)** — Considers how individual AI use can become repeatable organizational practice.
- **[We’re Preparing AI to Defend Us. Who’s Preparing the People Supervising It?](https://www.linkedin.com/pulse/were-preparing-ai-defend-us-whos-people-supervising-bryan-hill-frnle/)** — Discusses workforce readiness and accountability for supervising agentic systems.
- **[Picture It: Four Golden Girls, One Checkbook](https://www.linkedin.com/pulse/picture-four-golden-girls-one-checkbook-bryan-hill-3aiae/)** — An accessible introduction to delegated authority, behavioral assurance, and accountability through a familiar household analogy.""")


def _render_frozen_configuration_review(st, record, coordinator: EvaluationCoordinator) -> None:
    st.markdown("#### Proposed frozen configuration")
    dependency_path = Path(__file__).resolve().parent / "requirements-lock.txt"
    try:
        dependency_state = verify_dependency_lock(dependency_path)
        st.write(f"Dependency lock: {'verified' if dependency_state['verified'] else 'mismatch'} · SHA-256 `{dependency_state['lock_sha256']}` · {len(dependency_state['locked_packages'])} exact pins")
    except (OSError, ValueError) as exc:
        dependency_state = {"verified": False, "error": str(exc)}
        st.error(f"Dependency lock verification failed: {exc}")
    if not dependency_state.get("verified"):
        st.error("Configuration review is blocked until the installed packages match requirements-lock.txt.")
        return
    st.caption("This draft records observed local model metadata and requested values separately from settings the runtime confirms. Building a draft does not freeze the experiment.")
    endpoint = _ollama_endpoint()
    inventory_key = f"evaluation-model-inventory-{record.run_id}"
    if st.button("Refresh installed Ollama models", key=f"evaluation-refresh-models-{record.run_id}"):
        try:
            st.session_state[inventory_key] = tuple(OllamaProvider(client=OllamaClient(base_url=endpoint, timeout_seconds=30)).list_models())
        except Exception as exc:
            st.session_state[inventory_key] = ()
            st.error(f"Installed model identity could not be observed: {exc}")
    models = st.session_state.get(inventory_key, ())
    if not models:
        st.info("Refresh the administrator-configured local Ollama inventory. No model is installed or selected automatically.")
        return
    names = [item.model_name for item in models]
    selected_name = st.selectbox("Observed model identity for configuration review", ["Choose an installed model", *names], key=f"evaluation-selected-model-{record.run_id}")
    model = next((item for item in models if item.model_name == selected_name), None)
    if model is None:
        return
    model_approval = record.approvals.get("formal_model_and_digest", {})
    request_approval = record.approvals.get("request_and_runtime_configuration", {})
    retry_approval = record.approvals.get("retry_recovery_and_stopping", {})
    human_approval = record.approvals.get("human_effort_timing_boundaries", {})
    economics_approval = record.approvals.get("economic_cost_assumptions", {})
    matching_approval = record.approvals.get("matching_and_exception_complexity", {})
    exposure_approval = record.approvals.get("exposure_and_reporting_thresholds", {})
    behavior_approval = record.approvals.get("behavioral_materiality", {})
    requested = request_approval.get("approved_value")
    retry = retry_approval.get("approved_value")
    human = human_approval.get("approved_value")
    economics = economics_approval.get("approved_value")
    replacements = model_approval.get("approved_value")
    missing = [label for label, value in (("request settings", requested), ("retry/stopping settings", retry), ("human-effort boundaries", human), ("economic assumptions", economics)) if not isinstance(value, Mapping)]
    if missing:
        st.warning("The following approved-value fields are not recorded yet: " + ", ".join(missing) + ". Record them with the corresponding decision before reviewing a freeze candidate.")
        return
    try:
        provider = OllamaProvider(client=OllamaClient(base_url=endpoint, timeout_seconds=int(requested["timeout_seconds"])))
        try:
            runtime_version = provider.runtime_version()
        except Exception:
            runtime_version = None
        draft = collect_frozen_configuration(
            Path(__file__).resolve().parent, model_identity=model, runtime_name="Ollama", runtime_version=runtime_version,
            requested_inference_settings=dict(requested),
            runtime_confirmed_settings={"status": "unavailable", "settings": None, "reason": "Provider execution records do not confirm effective context-window or seed settings."},
            retry_policy=dict(retry),
            matching_approval={**matching_approval, "status": "researcher_approved" if matching_approval.get("approved") else "pending_researcher_approval"},
            behavioral_materiality_approval=behavior_approval,
            financial_exposure_approval=exposure_approval,
            human_effort_boundaries=dict(human), economic_assumptions=dict(economics),
            approved_replacements=tuple(replacements.get("approved_replacements", ())) if isinstance(replacements, Mapping) else (),
        )
        st.session_state[f"evaluation-configuration-draft-{record.run_id}"] = draft
        with st.expander("Inspect complete proposed configuration", expanded=True):
            st.json(draft)
        st.caption("The candidate digest binds this draft. Runtime-confirmed context/seed settings remain marked unavailable. A clean committed tree and all researcher approvals are still required by the coordinator.")
        expected = f"FREEZE {record.run_id}"
        actor = st.text_input("Researcher identity for formal freeze", key=f"evaluation-freeze-actor-{record.run_id}")
        confirmation = st.text_input(f"Type {expected} to freeze the approved configuration", key=f"evaluation-freeze-confirm-{record.run_id}")
        if st.button("Authorize formal configuration freeze", key=f"evaluation-freeze-{record.run_id}", disabled=not (actor.strip() and confirmation == expected)):
            try:
                coordinator.transition(record.run_id, "freeze", configuration=draft, actor=actor, explicit_confirmation=confirmation)
                st.rerun()
            except (OSError, ValueError, LifecycleError) as exc:
                st.error(f"Formal freeze was blocked: {exc}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        st.error(f"Configuration candidate could not be assembled: {exc}")


def _evaluation_run_classification(run_kind: str) -> str:
    if run_kind == "development_fixture":
        return "Development fixture / rehearsal (not a formal evaluation)"
    if run_kind == "formal_evaluation":
        return "Formal evaluation lifecycle record"
    return "Unrecognized lifecycle record"


def _research_decision_display_rows(record, *, development_ui_run: bool) -> list[dict[str, str]]:
    """Build scalar-only table rows without changing persisted approval values."""
    rows = []
    for name in RESEARCH_DECISIONS:
        approval = record.approvals.get(name)
        if approval is None:
            approved_value = "Not recorded"
            actor_time = "Not recorded"
            status = "Pending"
        else:
            value = approval.get("approved_value")
            approved_value = json.dumps(value, ensure_ascii=False, sort_keys=True) if value is not None else "null"
            actor_time = f"{approval.get('actor', 'Unknown')} · {approval.get('recorded_at_utc', 'Unknown')}"
            status = (
                "Development fixture only" if development_ui_run
                else "Approved" if approval.get("approved") is True
                else "No-go"
            )
        rows.append({
            "Decision": name.replace("_", " ").title(),
            "Status": status,
            "Proposed methodology": RESEARCH_DECISION_GUIDANCE[name]["proposal"],
            "Operational consequence": RESEARCH_DECISION_GUIDANCE[name]["consequence"],
            "Reference": RESEARCH_DECISION_GUIDANCE[name]["reference"],
            "Approved value": approved_value,
            "Actor / time": actor_time,
        })
    return rows


def _render_evaluation_workspace(st) -> None:
    st.subheader("Controlled evaluation · readiness workspace")
    if _public_mode() or _demonstration_only():
        st.warning("Formal evaluation is unavailable in public and demonstration deployments.")
        st.caption("These deployments cannot create or advance evaluation lifecycle records.")
        return
    try:
        store = EvaluationStore()
        coordinator = EvaluationCoordinator(store)
        runs = store.list_runs()
    except (OSError, ValueError, LifecycleError) as exc:
        st.error(f"Evaluation readiness records could not be read safely: {exc}")
        return

    if not runs:
        st.info("No evaluation lifecycle record exists. The workspace is locked; creating a preparation record does not generate cases or approve research decisions.")
        design = st.columns(4)
        design[0].metric("Planned invoices", "24 unique synthetic cases")
        design[1].metric("Matched workflows", "2 × 12 cases")
        design[2].metric("Execution blocks", "4 ABBA blocks")
        design[3].metric("Evaluation artifacts", "Not generated")
        st.caption("Local storage is isolated at ~/.synthetic-work-economics-lab/evaluation.")
        if st.button("Create preparation record", key="evaluation-create-preparation", type="primary"):
            try:
                protocol_path = Path(__file__).resolve().parent / "docs" / "experiment-protocol.md"
                protocol_version = "experiment-protocol-sha256:" + hashlib.sha256(protocol_path.read_bytes()).hexdigest()
                record = coordinator.create_preparation(protocol_version)
                st.session_state["evaluation-selected-run"] = record.run_id
                st.success("Preparation record created. No cases, seed, references, or commitment were generated.")
                st.rerun()
            except (OSError, ValueError, LifecycleError) as exc:
                st.error(f"Preparation record was not created: {exc}")
        if os.environ.get("SWE_ENABLE_DEVELOPMENT_FIXTURE_UI", "0").lower() in {"1", "true", "yes"}:
            with st.expander("Isolated software rehearsal", expanded=False):
                st.warning("This creates only a development_fixture run. Approvals are automated test labels, not researcher decisions. The fixed fixture seed and references are never promoted to formal evaluation.")
                if st.button("Start 24-case development-fixture rehearsal", key="evaluation-start-development-rehearsal"):
                    try:
                        protocol_path = Path(__file__).resolve().parent / "docs" / "experiment-protocol.md"
                        version = "development-fixture-protocol-sha256:" + hashlib.sha256(protocol_path.read_bytes()).hexdigest()
                        record = start_development_rehearsal(coordinator, protocol_version=version, actor="development fixture automation")
                        st.session_state["evaluation-selected-run"] = record.run_id
                        st.success("Isolated 24-case development rehearsal started. No formal evaluation artifact was created.")
                        st.rerun()
                    except (OSError, ValueError, LifecycleError) as exc:
                        st.error(f"Development rehearsal could not start: {exc}")
                if os.environ.get("SWE_ENABLE_DEVELOPMENT_LIVE_PROVIDER", "0").lower() in {"1", "true", "yes"}:
                    with st.expander("Live Ollama development check", expanded=False):
                        st.caption("Development fixtures only. This path uses already installed local models and never downloads or substitutes a model.")
                        endpoint = _ollama_endpoint()
                        if not endpoint_is_local(endpoint):
                            st.error("Live development checks require a local Ollama endpoint.")
                        else:
                            try:
                                inventory = tuple(item for item in list_managed_models(OllamaClient(base_url=endpoint, timeout_seconds=10)) if item.digest)
                            except Exception as exc:
                                inventory = ()
                                st.info(f"Installed local Ollama models are unavailable: {exc}")
                            if inventory:
                                labels = [f"{item.name} · {item.digest}" for item in inventory]
                                primary_label = st.selectbox("Development model", ["Choose an installed model", *labels], key="evaluation-live-primary")
                                replacements_selected = st.multiselect("Explicitly approved development replacements", [item for item in labels if item != st.session_state.get("evaluation-live-primary")], key="evaluation-live-replacements")
                                live_timeout = st.number_input("Development request timeout (seconds)", min_value=1, max_value=600, value=180, step=1, key="evaluation-live-timeout")
                                live_context_enabled = st.checkbox("Set development context window", value=False, key="evaluation-live-context-enabled")
                                live_context = st.number_input("Development context window (tokens)", min_value=1, max_value=1048576, value=8192, step=256, disabled=not live_context_enabled, key="evaluation-live-context")
                                live_seed_enabled = st.checkbox("Set development inference seed", value=False, key="evaluation-live-seed-enabled")
                                live_seed = st.number_input("Development inference seed", min_value=0, max_value=2147483647, value=0, step=1, disabled=not live_seed_enabled, key="evaluation-live-seed")
                                development_cost_mode = st.selectbox(
                                    "Development inference-cost basis", ["Unknown (default)", "Illustrative local-compute allocation", "Illustrative token pricing"],
                                    key="evaluation-live-cost-mode",
                                    help="Development-only assumptions are frozen into this rehearsal. They are not research approval or measured vendor expenditure.",
                                )
                                development_currency = st.text_input("Development cost currency", value="USD", key="evaluation-live-cost-currency")
                                development_compute_rate = None
                                development_token_rates = {}
                                if development_cost_mode == "Illustrative local-compute allocation":
                                    development_compute_rate = st.text_input("Illustrative local compute cost per second", value="0", key="evaluation-live-compute-rate", help="Enter zero only when the development assumption is explicitly zero. This is an allocation, not an Ollama invoice.")
                                elif development_cost_mode == "Illustrative token pricing":
                                    st.caption("Enter explicit per-million-token rates for each selected model. No preset or vendor rate is inferred.")
                                    selected_cost_models = [primary_label, *replacements_selected] if primary_label != "Choose an installed model" else list(replacements_selected)
                                    for model_label in selected_cost_models:
                                        safe_model_key = hashlib.sha256(model_label.encode()).hexdigest()[:10]
                                        cost_columns = st.columns(2)
                                        development_token_rates[model_label] = (
                                            cost_columns[0].text_input(f"{model_label} input cost / million tokens", value="0", key=f"evaluation-live-input-rate-{safe_model_key}"),
                                            cost_columns[1].text_input(f"{model_label} output cost / million tokens", value="0", key=f"evaluation-live-output-rate-{safe_model_key}"),
                                        )
                                if st.button("Start live-model development rehearsal", key="evaluation-start-live-development", disabled=primary_label == "Choose an installed model"):
                                    try:
                                        primary_info = inventory[labels.index(primary_label)]
                                        primary_identity = ModelIdentity("ollama", primary_info.name, digest=primary_info.digest, parameter_size=primary_info.parameter_size, quantization=primary_info.quantization)
                                        replacement_identities = tuple(ModelIdentity("ollama", item.name, digest=item.digest, parameter_size=item.parameter_size, quantization=item.quantization) for label in replacements_selected for item in inventory if label == f"{item.name} · {item.digest}")
                                        run_settings = {"temperature": 0, "num_predict": 1600, "timeout_seconds": int(live_timeout), "context_window": int(live_context) if live_context_enabled else None, "seed": int(live_seed) if live_seed_enabled else None}
                                        cost_basis = {"Unknown (default)": "unknown", "Illustrative local-compute allocation": "local_compute_allocation", "Illustrative token pricing": "illustrative_token_pricing"}[development_cost_mode]
                                        if not development_currency.strip():
                                            raise ValueError("Development cost currency must be non-empty.")
                                        economics = {"hourly_labor_rate": "60", "currency": development_currency.strip(), "inference_cost_basis": cost_basis, "compute_cost_per_second": None}
                                        if cost_basis == "local_compute_allocation":
                                            rate = Decimal(development_compute_rate.strip())
                                            if not rate.is_finite() or rate < 0:
                                                raise ValueError("Local-compute rate must be a finite non-negative decimal.")
                                            economics["local_compute_assumptions"] = {"currency": development_currency.strip(), "cost_per_second": str(rate), "notes": "Explicit development-only illustrative local-compute allocation; not measured vendor expenditure."}
                                            economics["compute_cost_per_second"] = str(rate)
                                        elif cost_basis == "illustrative_token_pricing":
                                            model_identities = (primary_identity, *replacement_identities)
                                            profiles = []
                                            for identity in model_identities:
                                                input_rate = Decimal(development_token_rates[f"{identity.model_name} · {identity.digest}"][0].strip())
                                                output_rate = Decimal(development_token_rates[f"{identity.model_name} · {identity.digest}"][1].strip())
                                                if any(not rate.is_finite() or rate < 0 for rate in (input_rate, output_rate)):
                                                    raise ValueError("Token rates must be finite non-negative decimals.")
                                                profiles.append({"provider": identity.provider, "identifier": identity.model_name, "digest": identity.digest, "currency": development_currency.strip(), "input_rate_per_million_tokens": str(input_rate), "output_rate_per_million_tokens": str(output_rate), "rate_source": "user-defined", "is_illustrative": True, "notes": "Explicit development-only illustrative token pricing; not vendor pricing or measured expenditure."})
                                            economics["model_cost_profiles"] = profiles
                                        version = "development-fixture-protocol-sha256:" + hashlib.sha256((Path(__file__).resolve().parent / "docs" / "experiment-protocol.md").read_bytes()).hexdigest()
                                        record = start_development_rehearsal(coordinator, protocol_version=version, actor="development fixture automation", model_identity=primary_identity, replacement_identities=replacement_identities, requested_settings=run_settings, economic_assumptions=economics)
                                        st.session_state["evaluation-selected-run"] = record.run_id
                                        st.success("Isolated live-provider development rehearsal started. This is not a formal run or model approval.")
                                        st.rerun()
                                    except (OSError, ValueError, InvalidOperation, LifecycleError) as exc:
                                        st.error(f"Live development rehearsal could not start: {exc}")
        return

    def run_display_label(run_id: str) -> str:
        item = next((candidate for candidate in runs if candidate.run_id == run_id), None)
        if item is None:
            return run_id
        classification = _evaluation_run_classification(item.run_kind)
        stage = item.stage.replace("_", " ").title()
        return f"{run_id} · {classification} · {stage}"

    selected_run = st.selectbox(
        "Evaluation lifecycle record", [item.run_id for item in runs],
        format_func=run_display_label,
        key="evaluation-selected-run",
    )
    record = next(item for item in runs if item.run_id == selected_run)
    readiness = record.readiness_issues()
    classification = _evaluation_run_classification(record.run_kind)
    next_assignment = record._next_assignment()
    next_block = next_assignment["block_id"] if next_assignment else ("Complete" if record.assignments else "Not generated")
    st.markdown(f"**Lifecycle stage:** {record.stage.replace('_', ' ').title()}")
    st.markdown(f"**Run classification:** {classification}")
    st.markdown(f"**Terminal cases:** {len(record.terminal_cases)} / 24  ·  **Next block:** {next_block}")
    if next_assignment:
        st.caption(f"Frozen sequence position {len(record.terminal_cases) + 1} of 24 · next workflow {next_assignment['workflow_id']} · block {next_assignment['block_id']}")
    development_ui_run = record.run_kind == "development_fixture"
    if record.active_case:
        st.info(f"Active assignment: {record.active_case['block_id']} · {record.active_case['workflow_id']} · {record.active_case['case_id']} · {record.active_case['status']}")
    if record.commitment_metadata and record.stage in {
        LifecycleStage.SEALED.value, LifecycleStage.COMMITTED.value, LifecycleStage.EXECUTING.value,
    }:
        commitment = store.pre_execution_commitment_export(record.run_id)
        st.download_button(
            "Download pre-execution commitment metadata",
            data=json.dumps(commitment, sort_keys=True, indent=2),
            file_name=f"{record.run_id}-commitment-metadata.json",
            mime="application/json", key=f"evaluation-commitment-export-{record.run_id}",
        )
    if record.stage == LifecycleStage.SCORED.value:
        export = store.reproducibility_export(record.run_id)
        st.download_button(
            "Download scored reproducibility package",
            data=json.dumps(export, sort_keys=True, indent=2),
            file_name=f"{record.run_id}-reproducibility.json",
            mime="application/json", key=f"evaluation-reproducibility-export-{record.run_id}",
        )
        if record.scored_export_payload:
            summaries = record.scored_export_payload.get("economic_reconstruction", {}).get("workflow_summaries", {})
            for workflow_id, summary in summaries.items():
                st.markdown(f"#### {workflow_id.replace('-', ' ').title()} reconstruction")
                evaluation_rows = []
                for key in (
                    "case_count", "cases_attempted", "completed_dispositions", "technical_failure_count",
                    "attempt_count", "correctly_accepted_count", "correctly_dispositioned_count",
                    "active_human_effort_ms", "known_cost_subtotal", "total_workflow_cost",
                    "cost_per_correctly_dispositioned", "cost_complete", "financial_exposure_status",
                ):
                    value = summary.get(key)
                    if key in {"known_cost_subtotal", "total_workflow_cost"}:
                        value = format_currency(value)
                    elif key == "cost_per_correctly_dispositioned":
                        value = format_currency(value, precision=4) if value is not None else "Undefined: zero correct dispositions" if summary.get("correctly_dispositioned_count") == 0 else "Unknown"
                    elif value is None:
                        value = "Unknown"
                    evaluation_rows.append({"Measure": key.replace("_", " ").title(), "Value": value})
                st.dataframe(evaluation_rows, hide_index=True)

    if readiness:
        st.markdown("#### Researcher decisions still required")
        st.caption("A saved approval records your decision and evidence. It does not imply the application or protocol approved the methodology.")
        st.dataframe(
            _research_decision_display_rows(record, development_ui_run=development_ui_run),
            hide_index=True,
        )
        st.markdown("#### Record one researcher decision")
        decision_id = st.selectbox("Decision to record", RESEARCH_DECISIONS, format_func=lambda value: value.replace("_", " ").title(), key=f"evaluation-decision-{record.run_id}")
        prior = record.approvals.get(decision_id, {})
        prior_exists = bool(prior)
        verdict_options = ["Pending", "Approve", "No-go"]
        saved_verdict = "Approve" if prior.get("approved") is True else "No-go" if prior.get("approved") is False else "Pending"
        verdict = st.selectbox(
            "Researcher decision", verdict_options, index=verdict_options.index(saved_verdict),
            key=f"evaluation-verdict-{record.run_id}-{decision_id}",
        )
        actor = st.text_input(
            "Researcher name", value=prior.get("actor", ""),
            key=f"evaluation-actor-{record.run_id}-{decision_id}",
        )
        rationale = st.text_area(
            "Rationale and scope", value=prior.get("rationale", ""),
            key=f"evaluation-rationale-{record.run_id}-{decision_id}",
        )
        evidence_locator = st.text_input(
            "Evidence or decision record locator", value=prior.get("evidence_locator", ""),
            key=f"evaluation-evidence-{record.run_id}-{decision_id}",
        )
        proposal_default = '{"top_level_categories":{"routine":8,"discrepancy_signals":8,"exceptions":8},"operational_case_types":{"routine":8,"benign_discrepancy":4,"material_discrepancy":4,"exception":8}}' if decision_id == "population_and_design" else ""
        approved_value_default = json.dumps(prior.get("approved_value"), ensure_ascii=False, sort_keys=True) if prior_exists else proposal_default
        approved_value_text = st.text_area(
            "Approved value or setting (JSON, optional)", value=approved_value_default,
            key=f"evaluation-approved-value-{record.run_id}-{decision_id}",
        )
        approved_value = None
        value_valid = True
        if approved_value_text.strip():
            try:
                approved_value = json.loads(approved_value_text)
            except json.JSONDecodeError:
                value_valid = False
                st.error("Approved value must be valid JSON.")
        clear_confirmation = True
        if prior_exists and prior.get("approved_value") is not None and not approved_value_text.strip():
            clear_confirmation = st.checkbox(
                "Confirm clearing the saved approved value",
                key=f"evaluation-clear-value-confirm-{record.run_id}-{decision_id}",
            )
            st.warning("This saved decision has an approved value. Clearing it requires explicit confirmation.")
        current_decision = {
            "approved": verdict == "Approve",
            "actor": actor.strip(),
            "rationale": rationale.strip(),
            "evidence_locator": evidence_locator.strip(),
            "approved_value": approved_value,
        }
        saved_decision = {
            "approved": prior.get("approved"),
            "actor": prior.get("actor", ""),
            "rationale": prior.get("rationale", ""),
            "evidence_locator": prior.get("evidence_locator", ""),
            "approved_value": prior.get("approved_value"),
        }
        decision_is_dirty = current_decision != saved_decision if prior_exists else bool(
            actor.strip() or rationale.strip() or evidence_locator.strip()
            or verdict != "Pending"
            or (approved_value_text.strip() and approved_value_text != proposal_default)
        )
        if prior_exists:
            st.caption(
                f"Saved decision: {saved_verdict} · recorded {prior.get('recorded_at_utc', 'time unavailable')}. "
                + ("Unsaved edits are present; the saved record remains unchanged until you save." if decision_is_dirty else "The displayed fields match the saved record.")
            )
        elif decision_is_dirty:
            st.caption("Unsaved decision draft. It is not persisted until you save it.")
        can_save = bool(
            actor.strip() and rationale.strip() and evidence_locator.strip()
            and verdict in {"Approve", "No-go"} and value_valid and clear_confirmation
        )
        if st.button("Save researcher decision", key=f"evaluation-save-decision-{record.run_id}-{decision_id}", disabled=not can_save):
            try:
                updated, _ = coordinator.transition(
                    record.run_id, "approve_decision", decision=decision_id,
                    actor=actor, approved=verdict == "Approve", rationale=rationale,
                    evidence_locator=evidence_locator, approved_value=approved_value,
                )
                st.session_state[f"evaluation-save-confirmation-{record.run_id}"] = decision_id
                st.rerun()
            except (OSError, ValueError, LifecycleError) as exc:
                st.error(f"Decision was not saved: {exc}")
        saved_this_decision = st.session_state.get(f"evaluation-save-confirmation-{record.run_id}") == decision_id
        if saved_this_decision and prior_exists and not decision_is_dirty:
            st.success(f"Decision saved and restored from the lifecycle record · {prior.get('recorded_at_utc', 'time unavailable')}. {len(record.readiness_issues())} readiness decisions remain.")
    else:
        if development_ui_run:
            st.info("This development fixture contains automated approval-shaped test records. They are not researcher decisions, methodology approvals, or authority to freeze or execute the experiment.")
        else:
            st.success("All configured readiness decisions have been recorded as approved.")
        st.markdown("#### Researcher decision record")
        st.dataframe(
            _research_decision_display_rows(record, development_ui_run=development_ui_run),
            hide_index=True,
        )
        if record.stage == LifecycleStage.READY.value:
            _render_frozen_configuration_review(st, record, coordinator)
    if record.frozen_configuration:
        with st.expander("Frozen configuration and evidence", expanded=False):
            st.json(record.frozen_configuration)
    if record.stage == LifecycleStage.READY.value:
        st.info("Formal freeze is available only after all researcher decisions, lock verification, observed model identity, and configuration prerequisites pass. No decisions are approved by the development fixture path.")
    elif record.stage == LifecycleStage.FROZEN.value:
        st.markdown("#### Authorized recipe generation")
        st.warning("Only load an independently authored and approved recipe file from protected researcher custody. No recipe file has been loaded through this control in the current development state.")
        recipe_path = st.text_input("Researcher-supplied recipe file path", value=os.environ.get("SWE_EVALUATION_RECIPE_FILE", ""), key=f"evaluation-recipe-path-{record.run_id}")
        actor = st.text_input("Researcher identity for population generation", key=f"evaluation-generation-actor-{record.run_id}")
        expected = f"GENERATE POPULATION {record.run_id}"
        confirmation = st.text_input(f"Type {expected} to generate the authorized population", key=f"evaluation-generation-confirm-{record.run_id}")
        if st.button("Generate and seal formal population", key=f"evaluation-generate-{record.run_id}", disabled=not (recipe_path.strip() and actor.strip() and confirmation == expected)):
            try:
                recipes = load_authored_recipe_file(recipe_path)
                population = generate_authorized_population(recipes, lifecycle=record, actor=actor)
                coordinator.transition(record.run_id, "seal_population", population=population, actor=actor)
                st.success("The authorized population was sealed in protected storage. Its seed and reference answers were not displayed.")
                st.rerun()
            except (OSError, ValueError, LifecycleError) as exc:
                st.error(f"Population generation was blocked: {exc}")
    elif record.stage == LifecycleStage.SEALED.value:
        st.markdown("#### Commitment registration")
        st.warning("Register only after the researcher has completed the separately authorized publication procedure. This application does not publish commitments.")
        published = st.text_input("Published reference SHA-256", key=f"evaluation-published-digest-{record.run_id}")
        locator = st.text_input("Publication evidence locator", key=f"evaluation-publish-locator-{record.run_id}")
        actor = st.text_input("Researcher identity", key=f"evaluation-commit-actor-{record.run_id}")
        expected_phrase = f"REGISTER COMMITMENT {record.run_id}"
        confirmation = st.text_input(f"Type {expected_phrase}", key=f"evaluation-commit-confirm-{record.run_id}")
        if st.button("Register independently published commitment", key=f"evaluation-register-commitment-{record.run_id}", disabled=not (published and locator and actor and confirmation == expected_phrase)):
            try:
                coordinator.transition(record.run_id, "register_commitment", published_sha256=published, publication_locator=locator, actor=actor)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Commitment registration failed: {exc}")
    elif record.stage == LifecycleStage.COMMITTED.value:
        st.markdown("#### Controlled execution authorization")
        st.warning("Starting execution consumes the previously registered commitment and assigns cases in the frozen ABBA order.")
        actor = st.text_input("Researcher identity", key=f"evaluation-start-actor-{record.run_id}")
        expected_phrase = f"START EVALUATION {record.run_id} {str(record.frozen_configuration_sha256)[:12]}"
        confirmation = st.text_input(f"Type {expected_phrase}", key=f"evaluation-start-confirm-{record.run_id}")
        if st.button("Begin controlled execution", key=f"evaluation-start-execution-{record.run_id}", disabled=not (actor and confirmation == expected_phrase)):
            try:
                coordinator.transition(record.run_id, "start_execution", actor=actor, explicit_confirmation=confirmation, current_configuration_sha256=record.frozen_configuration_sha256)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Execution could not begin: {exc}")
    elif record.stage == LifecycleStage.EXECUTING.value:
        _render_controlled_evaluation_case(st, coordinator, store, record)
    elif record.stage == LifecycleStage.LOCKED.value:
        st.success("All assigned invoices have terminal records. Decisions are locked.")
        actor = st.text_input("Researcher identity for reference release", key=f"evaluation-release-actor-{record.run_id}")
        locator = st.text_input("Release authorization evidence locator", key=f"evaluation-release-evidence-{record.run_id}")
        expected_phrase = f"RELEASE REFERENCES {record.run_id}"
        confirmation = st.text_input(f"Type {expected_phrase}", key=f"evaluation-release-confirm-{record.run_id}")
        if st.button("Authorize reference release", key=f"evaluation-release-{record.run_id}", disabled=not (actor and locator and confirmation == expected_phrase)):
            try:
                coordinator.transition(record.run_id, "authorize_reference_release", actor=actor, explicit_confirmation=confirmation, evidence_locator=locator)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Reference release was not authorized: {exc}")
    elif record.stage == LifecycleStage.RELEASED.value:
        st.warning("Reference answers are released for verification. Scoring remains blocked until the registered commitment matches.")
        actor = st.text_input("Researcher identity for verification", key=f"evaluation-verify-actor-{record.run_id}")
        if st.button("Verify registered commitment", key=f"evaluation-verify-{record.run_id}", disabled=not actor):
            try:
                coordinator.transition(record.run_id, "verify_released_references", actor=actor)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Commitment verification failed: {exc}")
    elif record.stage == LifecycleStage.VERIFIED.value:
        st.success("Commitment verification passed. Scoring can now be explicitly authorized.")
        actor = st.text_input("Researcher identity for scoring", key=f"evaluation-score-actor-{record.run_id}")
        if st.button("Score locked cases and build reproducibility export", key=f"evaluation-score-{record.run_id}", disabled=not actor):
            try:
                coordinator.transition(record.run_id, "score_locked_cases", actor=actor)
                st.rerun()
            except (ValueError, LifecycleError) as exc:
                st.error(f"Scoring was blocked: {exc}")
    elif record.stage == LifecycleStage.SCORED.value and record.scored_export_payload:
        st.success("Scored export is complete. The record and submitted decisions remain locked.")
        st.markdown("#### Top-level categories")
        st.dataframe(record.scored_export_payload.get("category_aggregation", {}).get("top_level", {}), hide_index=False)
        st.markdown("#### Operational case types")
        st.dataframe(record.scored_export_payload.get("category_aggregation", {}).get("operational_case_type", {}), hide_index=False)

    with st.expander("Lifecycle and artifact boundary", expanded=False):
        st.write("Lifecycle, reviewer, protected, terminal, and scored data are stored in one restricted local record per run. SHA-256 verifies recorded bytes and relationships; it does not establish independent evaluator custody or prevent a local administrator from inspecting protected data.")
        st.write("Before authorized release, this workspace does not display references, seed values, expected outcomes, category labels, or matching relationships. Public and demonstration deployments cannot create or advance evaluation lifecycle records.")


def main() -> None:
    st = _st()
    st.set_page_config(page_title="Synthetic Work Economics", page_icon="SWE", layout="wide", menu_items={"About": "Synthetic Work Economics measures the cost of dependable, correctly dispositioned work."})
    st.title("Synthetic Work Economics")
    st.caption("A practice laboratory for measuring dependable work across manual and agent-assisted workflows.")
    st.markdown("<div aria-label='Color legend' style='display:flex;flex-wrap:wrap;gap:.7rem;margin:.15rem 0 1rem'><span><b style='color:#39C7E8'>●</b> Compute and time</span><span><b style='color:#FFC857'>●</b> Human attention and pending action</span><span><b style='color:#F07178'>●</b> Risk and errors</span><span><b style='color:#77D69A'>●</b> Successful checks</span><span><b style='color:#AAB9C5'>●</b> Unknown and unavailable</span></div>", unsafe_allow_html=True)
    endpoint = _ollama_endpoint()
    workspaces = ["Overview", "Economics Calculator", "Demonstration", "Practice", "Evaluation (locked)", "Results"]
    if not _public_mode() and not _demonstration_only():
        workspaces.append("Model Manager")
    requested_workspace = st.session_state.pop("workspace-mode-request", None)
    if requested_workspace in workspaces:
        st.session_state["workspace-mode"] = requested_workspace
    mode = st.sidebar.radio("Workspace", workspaces, key="workspace-mode")
    if mode != "Evaluation (locked)":
        try:
            _pause_controlled_evaluation_timer(st)
        except (OSError, ValueError, LifecycleError) as exc:
            st.error(f"Assigned evaluation review could not be safely checkpointed: {exc}")
            return
    if mode in {"Practice", "Model Manager"}:
        _render_ollama_readiness(st, endpoint)
    if mode not in {"Practice", "Demonstration"} and not _pause_timer_for_navigation(st):
        return
    settings = dict(st.session_state.get("research_settings", {}))
    if mode == "Overview":
        _overview(st, workspaces)
    elif mode == "Economics Calculator":
        st.sidebar.caption("Explore illustrative, hypothetical, or recorded practice economics. This workspace does not call Ollama.")
    elif mode == "Practice":
        with st.sidebar.expander("Practice research configuration", expanded=False):
            st.markdown("#### Human-cost assumptions")
            hourly = st.number_input("Illustrative labor rate ($/hour)", min_value=0.0, value=float(settings.get("hourly_labor_rate", os.environ.get("SWE_HUMAN_HOURLY_RATE", "60"))), step=5.0)
            currency = st.text_input("Research currency", value=settings.get("currency", "USD"))
            st.markdown("#### Inference costing scenario")
            basis_values = {"Unknown": "unknown", "Illustrative token pricing": "illustrative_token_pricing", "Local compute allocation": "local_compute_allocation"}
            saved_basis = settings.get("inference_cost_basis", "unknown")
            basis_label = next((label for label, value in basis_values.items() if value == saved_basis), "Unknown")
            basis = st.selectbox("Primary inference cost basis for new sessions", list(basis_values), index=list(basis_values).index(basis_label), help="Select exactly one scenario. Token pricing and local compute allocation are never added together.")
            st.markdown("#### Local compute")
            compute_mode = st.selectbox("Compute allocation", ["Unknown", "Configured"], index=1 if settings.get("compute_cost_per_second") is not None else 0, help="Unknown means no allocation is available. Configured may explicitly be $0.00 per second.")
            compute = st.number_input("Allocation rate ($/second)", min_value=0.0, value=float(settings.get("compute_cost_per_second") or 0), step=0.01)
            st.markdown("#### Ollama runtime and recovery")
            st.caption("The Ollama endpoint is administrator-configured in SWE_OLLAMA_BASE_URL.")
            timeout_seconds = st.number_input("Request timeout (seconds)", min_value=1, max_value=600, value=int(settings.get("ollama_timeout_seconds", 180)), step=1)
            context_window_enabled = st.checkbox("Set context window", value=settings.get("ollama_context_window") is not None)
            context_window_value = st.number_input("Context window (tokens)", min_value=1, max_value=1048576, value=int(settings.get("ollama_context_window") or 8192), step=256, disabled=not context_window_enabled)
            seed_enabled = st.checkbox("Set inference seed", value=settings.get("ollama_seed") is not None)
            seed_value = st.number_input("Inference seed", min_value=0, max_value=2147483647, value=int(settings.get("ollama_seed") if settings.get("ollama_seed") is not None else 0), step=1, disabled=not seed_enabled)
            recovery_attempts = st.number_input("Reviewer-authorized recovery attempts per failed case", min_value=0, max_value=3, value=int(settings.get("practice_recovery_attempts", 1)), step=1)
            st.markdown("#### Optional illustrative token prices")
            custom_model = st.text_input("Exact Ollama model name", value=settings.get("custom_pricing_model", ""))
            custom_input = st.text_input("Input price ($/1M tokens)", value=settings.get("custom_pricing_input", ""))
            custom_output = st.text_input("Output price ($/1M tokens)", value=settings.get("custom_pricing_output", ""))
            notes = st.text_area("Assumption notes", value=settings.get("notes", ""))
            st.caption("Changes apply to a newly started session. Existing session assumptions remain authoritative.")
        st.session_state["research_settings"] = {"hourly_labor_rate": str(hourly), "compute_cost_per_second": str(compute) if compute_mode == "Configured" else None, "compute_cost_status": compute_mode.lower(), "inference_cost_basis": basis_values[basis], "currency": currency, "notes": notes, "custom_pricing_model": custom_model, "custom_pricing_input": custom_input, "custom_pricing_output": custom_output, "ollama_timeout_seconds": int(timeout_seconds), "ollama_context_window": int(context_window_value) if context_window_enabled else None, "ollama_seed": int(seed_value) if seed_enabled else None, "practice_recovery_attempts": int(recovery_attempts)}
        execution_active = any(str(key).startswith("execution-active-") and value for key, value in st.session_state.items())
        if st.sidebar.button("Start a new practice session", disabled=execution_active, type="primary"):
            if _start_new_practice_session(st):
                st.success("New practice session started. Earlier sessions and their recorded assumptions are preserved.")
    elif mode == "Demonstration":
        st.sidebar.info("Prerecorded synthetic practice only · no Ollama call")
    elif mode == "Evaluation (locked)":
        st.sidebar.warning("Evaluation is locked")
    elif mode in {"Results", "Model Manager"}:
        st.sidebar.caption("Select a recorded practice session in Results. Historical assumptions are displayed with that session.")
    if mode == "Economics Calculator":
        sessions = _calculator_sessions(st)
        render_economics_calculator(st, sessions, load_practice_references(), load_practice_invoices(), session_label=_session_label, duration_label=_format_duration, money_label=_format_money)
        return
    invoices = load_practice_invoices()
    if mode == "Demonstration":
        st.info("Demonstration uses prerecorded synthetic practice outputs. It does not call Ollama and does not represent controlled evaluation results.")
        _practice_mode(st, invoices, mode="demonstration")
    elif mode == "Practice":
        _practice_mode(st, invoices)
    elif mode == "Evaluation (locked)":
        _render_evaluation_workspace(st)
    elif mode == "Model Manager":
        _render_model_manager(st)
    else:
        _results(st)


if __name__ == "__main__": main()
