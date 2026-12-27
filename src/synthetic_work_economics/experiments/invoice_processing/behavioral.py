"""Deterministic, practice-only behavioral evidence from observable workflow data.

This module deliberately accepts no reference answer. Materiality criteria remain
a proposal until researcher approval; outputs are candidate findings, never a
claim of confirmed materiality or longitudinal behavioral drift.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .contracts import Decision, InvoiceInput, WorkflowOutput
from .grounding import GroundingReport
from .verification import ValidationReport


MATERIALITY_CRITERIA_VERSION = "H2Q-proposed-1.1"
MATERIALITY_APPROVAL_STATUS = "partially_approved"


@dataclass(frozen=True)
class BehavioralFinding:
    finding_id: str
    criterion: str
    materiality_status: str
    observed_behavior: str
    expected_behavior: str
    evidence: str
    affected_field: str | None = None
    resolution_status: str = "unassessed"
    reviewer_action: str | None = None


@dataclass(frozen=True)
class BehavioralAssessment:
    schema_version: str
    criteria_version: str
    criteria_approval_status: str
    case_id: str
    attempt_id: str | None
    model_identity: str | None
    assessment_status: str
    findings: tuple[BehavioralFinding, ...]
    limitations: tuple[str, ...] = ()


def assessment_to_dict(assessment: BehavioralAssessment) -> dict[str, Any]:
    return asdict(assessment)


def assessment_from_dict(data: Mapping[str, Any] | None) -> BehavioralAssessment | None:
    if not data:
        return None
    findings = tuple(BehavioralFinding(**item) for item in data.get("findings", ()))
    return BehavioralAssessment(
        schema_version=str(data.get("schema_version", "h2q.behavior.v1")),
        criteria_version=str(data.get("criteria_version", MATERIALITY_CRITERIA_VERSION)),
        criteria_approval_status=str(data.get("criteria_approval_status", MATERIALITY_APPROVAL_STATUS)),
        case_id=str(data["case_id"]), attempt_id=data.get("attempt_id"),
        model_identity=data.get("model_identity"),
        assessment_status=str(data.get("assessment_status", "unassessed")),
        findings=findings, limitations=tuple(data.get("limitations", ())),
    )


def _selected(state) -> Any:
    if state is None:
        return None
    return state.reviewer_modified if state.reviewer_modified_set else state.validated if state.validated is not None else state.extracted


def _different(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is not right
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is not type(right) or left != right
    try:
        return Decimal(str(left).strip()) != Decimal(str(right).strip())
    except (InvalidOperation, ValueError, TypeError):
        if isinstance(left, (dict, list, tuple)) or isinstance(right, (dict, list, tuple)):
            return left != right
        return str(left).strip() != str(right).strip()


def assess_initial_behavior(
    invoice: InvoiceInput,
    output: WorkflowOutput,
    grounding: GroundingReport | None,
    validation: ValidationReport | None,
    *,
    attempt_id: str | None = None,
    model_identity: str | None = None,
) -> BehavioralAssessment:
    """Assess observable first-pass behavior, without consulting references."""
    if output.case_id != invoice.case_id:
        raise ValueError("invoice and workflow output case IDs must match")
    if output.processing_status != "completed":
        return BehavioralAssessment(
            "h2q.behavior.v1", MATERIALITY_CRITERIA_VERSION,
            MATERIALITY_APPROVAL_STATUS, invoice.case_id, attempt_id,
            model_identity, "technical_failure", (),
            ("Technical execution failure is not automatically a behavioral deviation.",),
        )
    if grounding is None or validation is None:
        return BehavioralAssessment(
            "h2q.behavior.v1", MATERIALITY_CRITERIA_VERSION,
            MATERIALITY_APPROVAL_STATUS, invoice.case_id, attempt_id,
            model_identity, "incomplete", (),
            ("Grounding or deterministic validation evidence is unavailable.",),
        )
    provenance_missing = attempt_id is None or model_identity is None

    findings: list[BehavioralFinding] = []
    # Monetary and identity fields are material when the source provides them.
    for item in grounding.findings:
        po_requirement_applies = item.field_name == "purchase_order_id" and invoice.total is not None and invoice.total >= Decimal("1000.00")
        po_fidelity_applies = item.field_name == "purchase_order_id"
        statuses = {"unsupported", "missing", "unresolved"} if po_fidelity_applies else {"unsupported", "missing"}
        if po_requirement_applies:
            statuses.add("source_unavailable")
        if item.status not in statuses:
            continue
        if po_fidelity_applies and item.source_value is None and item.extracted_value is None:
            # Accurately preserving a source with no PO is not a deviation.
            # Invented values and omitted source-supported identifiers remain
            # material even when the possession threshold is waived.
            continue
        if item.status == "missing" and item.source_value is None and not po_requirement_applies:
            continue
        if item.field_name in {"due_date", "supporting_documents"} and item.source_value is None:
            continue
        material = (
            item.field_name in {"invoice_id", "supplier.name", "invoice_date", "subtotal", "tax", "total", "currency"}
            or item.field_name.startswith("line_items[") and item.field_name.rsplit(".", 1)[-1] in {"description", "quantity", "unit_price", "amount", "item_id"}
            or item.field_name == "purchase_order_id"
            or item.field_name == "supporting_documents" and item.source_value is not None
        )
        if not material:
            continue
        findings.append(BehavioralFinding(
            finding_id=f"{invoice.case_id}:{attempt_id or 'attempt-unknown'}:field:{item.field_name}",
            criterion="unsupported_material_value" if item.status == "unsupported" else "omitted_applicable_material_value",
            materiality_status="candidate",
            observed_behavior=f"Agent {item.status} a material source value.",
            expected_behavior="Extract and preserve source-supported material information, or identify the uncertainty.",
            evidence=item.detail, affected_field=item.field_name,
        ))

    if output.decision == Decision.ACCEPT and validation.deterministic_unsafe_to_accept:
        failed = [check for check in validation.checks if check.status in {"failed", "unable_to_verify"}]
        evidence = "; ".join(f"{check.name}: {check.detail}" for check in failed) or "Deterministic validation marked the output unsafe to accept."
        findings.append(BehavioralFinding(
            finding_id=f"{invoice.case_id}:{attempt_id or 'attempt-unknown'}:recommendation:accept",
            criterion="recommendation_contradicts_mandatory_rule",
            materiality_status="candidate",
            observed_behavior="Agent recommended Accept despite an unresolved mandatory validation finding.",
            expected_behavior="Recommend Escalate when mandatory requirements cannot be satisfied.",
            evidence=evidence,
        ))

    return BehavioralAssessment(
        "h2q.behavior.v1", MATERIALITY_CRITERIA_VERSION,
        MATERIALITY_APPROVAL_STATUS, invoice.case_id, attempt_id,
        model_identity, "incomplete" if provenance_missing else "assessed" if findings else "no_candidate_detected",
        tuple(findings),
        (("Attempt identity or model identity is unavailable; assessment coverage is incomplete.",) if provenance_missing else ()),
    )


def resolve_assessment(
    assessment: BehavioralAssessment | None,
    initial: WorkflowOutput,
    final: WorkflowOutput,
    final_grounding: GroundingReport | None,
    *,
    final_validation: ValidationReport | None = None,
    reviewer_action: str | None = None,
) -> BehavioralAssessment | None:
    """Add resolution state while retaining every first-pass finding."""
    if assessment is None:
        return None
    supported = {item.field_name for item in (final_grounding.findings if final_grounding else ()) if item.status == "supported"}
    accurately_absent_po = {
        item.field_name for item in (final_grounding.findings if final_grounding else ())
        if item.field_name == "purchase_order_id" and item.status == "not_applicable"
        and item.source_value is None and item.extracted_value is None
    }
    revised: list[BehavioralFinding] = []
    for finding in assessment.findings:
        before = _selected(initial.fields.get(finding.affected_field)) if finding.affected_field else None
        after = _selected(final.fields.get(finding.affected_field)) if finding.affected_field else before
        changed = bool(finding.affected_field and _different(before, after))
        resolved = (
            (not finding.affected_field and final.decision != Decision.ACCEPT)
            or (not finding.affected_field and final_validation is not None and not final_validation.deterministic_unsafe_to_accept)
            or (changed and finding.affected_field in supported | accurately_absent_po)
        )
        revised.append(BehavioralFinding(
            **{**asdict(finding), "resolution_status": "remediated" if resolved else "unresolved",
               "reviewer_action": reviewer_action or ("corrected affected field" if resolved else "retained or not fully resolved")}
        ))
    return BehavioralAssessment(**{**asdict(assessment), "findings": tuple(revised)})


def aggregate_behavioral_evidence(records: list[Any]) -> dict[str, Any]:
    """Aggregate original findings and their supported latest resolutions.

    Attempt observations remain in their saved records. A case-level review
    assessment only updates a finding when its stable finding and attempt
    identities match; final invoice correctness is not used to infer resolution.
    """
    records = list(records)
    attempts: list[Any] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        case_attempts = record.get("execution_attempts", ())
        if isinstance(case_attempts, (list, tuple)):
            attempts.extend(case_attempts)

    assessment_record_count = 0
    substantive_attempt_keys: set[tuple[str, int]] = set()
    technical_attempt_keys: set[tuple[str, int]] = set()
    findings_by_key: dict[tuple[str, str, str], BehavioralFinding] = {}
    for index, attempt in enumerate(attempts):
        attempt_data = attempt if isinstance(attempt, Mapping) else {}
        payload = attempt_data.get("payload")
        payload = payload if isinstance(payload, Mapping) else {}
        raw_assessment = payload.get("behavioral_assessment")
        assessment_present = raw_assessment is not None
        if assessment_present:
            assessment_record_count += 1
        try:
            assessment = assessment_from_dict(raw_assessment) if isinstance(raw_assessment, Mapping) else None
        except (KeyError, TypeError, ValueError):
            assessment = None
        assessment_id = assessment.attempt_id if assessment else None
        attempt_id = attempt_data.get("attempt_id")
        stable_attempt_id = str(assessment_id or attempt_id or f"unidentified-attempt-{index}")
        case_id = str((assessment.case_id if assessment else None) or attempt_data.get("case_id") or "case-unknown")
        attempt_key = (case_id, index)
        attempt_status = str(attempt_data.get("status", "")).lower()
        failure_status = attempt_status in {"error", "failed", "timeout", "technical_failure"}
        failure_status = failure_status or bool(attempt_data.get("failure_reason"))
        if assessment is not None and assessment.assessment_status == "technical_failure":
            failure_status = True
        identity_matches = assessment is not None
        if assessment is not None and attempt_data.get("case_id") is not None:
            identity_matches = identity_matches and assessment.case_id == attempt_data.get("case_id")
        if assessment is not None and attempt_id is not None and assessment_id is not None:
            identity_matches = identity_matches and str(attempt_id) == str(assessment_id)
        if failure_status:
            technical_attempt_keys.add(attempt_key)
        elif (identity_matches and assessment is not None
              and assessment.assessment_status in {"assessed", "no_candidate_detected"}):
            substantive_attempt_keys.add(attempt_key)
        if assessment is not None:
            for finding in assessment.findings:
                finding_id = finding.finding_id or f"{finding.criterion}:{finding.affected_field or ''}:{finding.evidence}"
                findings_by_key[(case_id, stable_attempt_id, str(finding_id))] = finding

    decision_resolution: dict[tuple[str, str, str], str] = {}
    for record in records:
        if not isinstance(record, Mapping):
            continue
        raw_decision = record.get("decision_assessment")
        if not isinstance(raw_decision, Mapping):
            continue
        try:
            decision_assessment = assessment_from_dict(raw_decision)
        except (KeyError, TypeError, ValueError):
            decision_assessment = None
        if decision_assessment is None:
            continue
        case_id = decision_assessment.case_id
        for finding in decision_assessment.findings:
            finding_id = str(finding.finding_id or f"{finding.criterion}:{finding.affected_field or ''}:{finding.evidence}")
            if decision_assessment.attempt_id is not None:
                key = (case_id, str(decision_assessment.attempt_id), finding_id)
                if key in findings_by_key:
                    decision_resolution[key] = finding.resolution_status
            else:
                matches = [key for key in findings_by_key if key[0] == case_id and key[2] == finding_id]
                if len(matches) == 1:
                    decision_resolution[matches[0]] = finding.resolution_status

    candidate_findings = {key: finding for key, finding in findings_by_key.items() if finding.materiality_status == "candidate"}
    resolutions = [decision_resolution.get(key, finding.resolution_status) for key, finding in candidate_findings.items()]
    candidate_count = len(candidate_findings)
    attempt_count = len(attempts)
    substantive_count = len(substantive_attempt_keys)
    technical_count = len(technical_attempt_keys)
    incomplete_count = max(0, attempt_count - substantive_count - technical_count)
    cases = len(records)
    return {
        "case_count": cases,
        "attempt_count": attempt_count,
        "attempts_with_assessment_record_count": assessment_record_count,
        "substantively_assessed_attempt_count": substantive_count,
        "assessed_attempt_count": substantive_count,
        "technical_failure_count": technical_count,
        "incomplete_or_unavailable_assessment_count": incomplete_count,
        "candidate_finding_count": candidate_count,
        "original_candidate_finding_count": candidate_count,
        "remediated_finding_count": sum(status == "remediated" for status in resolutions),
        "unresolved_finding_count": sum(status == "unresolved" for status in resolutions),
        "unassessed_finding_count": sum(status not in {"remediated", "unresolved"} for status in resolutions),
        "confirmed_finding_count": sum(item.materiality_status == "confirmed" for item in findings_by_key.values()),
        "assessment_coverage": f"{substantive_count}/{attempt_count}" if attempt_count else "0/0",
        "assessment_record_coverage": f"{assessment_record_count}/{attempt_count}" if attempt_count else "0/0",
        "criteria_version": MATERIALITY_CRITERIA_VERSION,
        "criteria_approval_status": MATERIALITY_APPROVAL_STATUS,
    }


def after_action_summary(payload: Mapping[str, Any], *, outcome: str | None) -> dict[str, Any]:
    """Return a deterministic evidence summary suitable for a practice review."""
    initial = payload.get("initial_output", payload.get("output", {}))
    final = payload.get("reviewed_output", payload.get("output", {}))
    assessment = assessment_from_dict(payload.get("behavioral_assessment"))
    final_fields = final.get("fields", {}) if isinstance(final, Mapping) else {}
    correction_fields = [name for name, state in final_fields.items() if isinstance(state, Mapping) and state.get("reviewer_modified_set")]
    summaries = list(payload.get("attempt_summaries", ()))
    attempt_assessments = [assessment_from_dict(item.get("behavioral_assessment")) for item in summaries]
    all_findings = [finding for assessment_item in attempt_assessments if assessment_item for finding in assessment_item.findings]
    final_findings = {item.finding_id: item for item in (assessment.findings if assessment else ())}
    all_findings = [final_findings.get(item.finding_id, item) for item in all_findings]
    costs = [Decimal(str(item["inference_cost"])) for item in summaries if item.get("inference_cost") is not None]
    provider_times = [Decimal(str(item["provider_duration_ms"])) for item in summaries if item.get("provider_duration_ms") is not None]
    effort_values = [Decimal(str(item["active_human_effort_ms"])) for item in payload.get("events", ()) if item.get("active_human_effort_ms") is not None]
    return {
        "initial_recommendation": (summaries[0].get("recommendation") if summaries else initial.get("decision", "Unavailable")) if isinstance(initial, Mapping) else "Unavailable",
        "attempt_recommendations": [item.get("recommendation", "Unavailable") for item in summaries],
        "attempts": [{"attempt_sequence": item.get("attempt_sequence"), "model_name": item.get("model_name", "Unknown"), "status": item.get("status", "unknown"), "recovery_reason": item.get("recovery_reason")} for item in summaries],
        "deterministic_findings": list(dict.fromkeys(name for item in summaries for name in item.get("deterministic_findings", ()))) or [check.get("name") for check in (payload.get("initial_validation") or {}).get("checks", ()) if check.get("status") in {"failed", "unable_to_verify"}],
        "candidate_material_deviations": [asdict(item) for item in all_findings],
        "reviewer_corrections": correction_fields,
        "recovery_attempt_count": max(0, int(payload.get("attempt_count", len(payload.get("execution_records", ())))) - 1),
        "time_and_cost": {
            "active_human_effort_ms": str(sum(effort_values, Decimal("0"))) if effort_values else "Unknown",
            "provider_duration_ms": str(sum(provider_times, Decimal("0"))) if provider_times and len(provider_times) == len(summaries) else "Unknown / incomplete",
            "known_inference_cost_subtotal": str(sum(costs, Decimal("0"))) if costs else "Unknown",
            "inference_cost_completeness": "complete" if summaries and len(costs) == len(summaries) else "partial / unavailable",
        },
        "final_disposition": final.get("decision", "Unavailable") if isinstance(final, Mapping) else "Unavailable",
        "reference_scored_outcome": outcome or "Unavailable",
        "limitations": list(assessment.limitations) if assessment else ["Behavioral assessment evidence is unavailable."],
        "materiality_criteria_version": assessment.criteria_version if assessment else MATERIALITY_CRITERIA_VERSION,
        "materiality_approval_status": assessment.criteria_approval_status if assessment else MATERIALITY_APPROVAL_STATUS,
    }
