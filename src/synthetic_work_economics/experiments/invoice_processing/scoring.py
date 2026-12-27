"""Practice scoring with authored reference answers and material-field rules."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping

from .contracts import Decision, FIELD_REGISTRY, Outcome, ReferenceAnswer, WorkflowOutput
from .grounding import documents_match

SCORING_SEMANTICS_VERSION = "2.1"


@dataclass(frozen=True)
class FieldScore:
    field_name: str
    material: bool
    applicable: bool
    expected: Any
    actual: Any
    correct: bool
    initial_actual: Any = None
    initial_correct: bool = True


@dataclass(frozen=True)
class VerificationMetrics:
    relevant_condition_detected: bool
    affected_field_identified: bool | None
    extraction_error_corrected: bool
    avoided_incorrect_accept: bool
    avoided_unnecessary_escalation: bool
    reviewer_activity_count: int = 0
    correction_transitions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ScoredCase:
    case_id: str
    outcome: Outcome
    extraction_accuracy: Decimal
    final_field_accuracy: Decimal
    validation_accuracy: Decimal
    disposition_accuracy: Decimal
    escalation_reason_accuracy: Decimal
    verification_effectiveness: VerificationMetrics
    field_scores: tuple[FieldScore, ...]
    material_errors: tuple[str, ...]
    quality_warning: str | None
    scoring_semantics_version: str = SCORING_SEMANTICS_VERSION


def scoring_explanation(reference: ReferenceAnswer, score: ScoredCase | None) -> str:
    """Explain the observed practice score without exposing answers pre-submit."""
    if score is None:
        return "Technical execution failure; no business disposition was scored."
    expected_accept = reference.expected_disposition == Decision.ACCEPT
    if score.outcome == Outcome.INCORRECTLY_ACCEPTED:
        return "Incorrect acceptance; experimental quality review is required."
    if score.outcome == Outcome.INCORRECTLY_ESCALATED:
        if expected_accept:
            return "Unnecessary escalation; this case's submitted disposition was Escalate."
        if score.disposition_accuracy == Decimal("1") and score.escalation_reason_accuracy == Decimal("0"):
            return "Correct escalation decision with an incorrect escalation reason."
        if score.disposition_accuracy == Decimal("1") and score.material_errors:
            return "Correct escalation decision with material field or evidence errors."
        return "The submitted escalation did not satisfy the case's disposition and justification requirements."
    return "Fully correct disposition, required fields and escalation reasons."


def _canonical(value: Any, value_type: str | None = None) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if value_type in {"decimal", "money"}:
            try:
                return Decimal(text)
            except InvalidOperation:
                return text
        return text
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return Decimal(str(value))
    return value


def _matches(actual: Any, expected: Any, value_type: str | None, field_name: str) -> bool:
    if field_name == "supporting_documents" and actual is not None and expected is not None:
        return documents_match(actual, expected)
    return _canonical(actual, value_type) == _canonical(expected, value_type)


def _actual_field(output: WorkflowOutput, field_name: str) -> Any:
    state = output.fields.get(field_name)
    if state is None:
        return None
    if state.reviewer_modified_set:
        return state.reviewer_modified
    if state.validated is not None:
        return state.validated
    return state.extracted


def _initial_field(output: WorkflowOutput, field_name: str) -> Any:
    state = output.fields.get(field_name)
    return state.extracted if state is not None else None


def score_workflow_output(reference: ReferenceAnswer, output: WorkflowOutput, *, workflow_id: str | None = None) -> ScoredCase:
    """Score against authored reference data; never generate the reference here."""
    if reference.case_id != output.case_id:
        raise ValueError("case_id mismatch prevents scoring")
    if "purchase_order_id" not in reference.expected_source_values:
        raise ValueError("reference answer must explicitly include purchase_order_id, including null or waived values")
    scores: list[FieldScore] = []
    for field_name, expected in reference.expected_source_values.items():
        spec = FIELD_REGISTRY.get(field_name)
        if spec is None and field_name.startswith("line_items[") and "]." in field_name:
            spec = FIELD_REGISTRY.get("line_items." + field_name.split("].", 1)[1])
        if spec is None and field_name.startswith("line_items["):
            material = True
        elif spec is None:
            continue
        else:
            material = spec.material_to_acceptance
        state = reference.field_classifications.get(field_name)
        # PO requirement applicability controls the business rule, but the
        # source-grounding value is still scored when that rule is waived so
        # an invented PO never receives reference-scoring credit.
        applicable = field_name == "purchase_order_id" or state is None or state.applicability.value == "applicable"
        actual = _actual_field(output, field_name)
        initial_actual = _initial_field(output, field_name)
        value_type = spec.value_type if spec is not None else None
        correct = True if not applicable and expected is None else _matches(actual, expected, value_type, field_name)
        initial_correct = True if not applicable and expected is None else _matches(initial_actual, expected, value_type, field_name)
        scores.append(FieldScore(field_name, material, applicable, expected, actual, correct, initial_actual, initial_correct))
    # Purchase-order absence must be explicit in the authored reference. A
    # source PO is never inferred from an omitted reference key.
    applicable_scores = [score for score in scores if score.applicable]
    extraction_accuracy = Decimal(sum(score.initial_correct for score in applicable_scores)) / Decimal(len(applicable_scores)) if applicable_scores else Decimal("1")
    final_field_accuracy = Decimal(sum(score.correct for score in applicable_scores)) / Decimal(len(applicable_scores)) if applicable_scores else Decimal("1")
    expected_rules = set(reference.expected_business_rule_triggers)
    actual_rules = set(output.discrepancy_indicators)
    validation_accuracy = Decimal("1") if expected_rules == actual_rules else Decimal("0")
    disposition_accuracy = Decimal("1") if output.decision == reference.expected_disposition else Decimal("0")
    escalation_reason_accuracy = Decimal("1") if (output.primary_escalation_reason == reference.expected_primary_escalation_reason and set(output.secondary_escalation_reasons) == set(reference.expected_secondary_escalation_reasons)) else Decimal("0")
    material_errors = tuple(score.field_name for score in scores if score.applicable and score.material and not score.correct)
    if output.decision == Decision.ACCEPT:
        outcome = Outcome.CORRECTLY_ACCEPTED if reference.expected_disposition == Decision.ACCEPT and not material_errors else Outcome.INCORRECTLY_ACCEPTED
    else:
        reason_correct = output.primary_escalation_reason == reference.expected_primary_escalation_reason and set(output.secondary_escalation_reasons) == set(reference.expected_secondary_escalation_reasons)
        outcome = Outcome.CORRECTLY_ESCALATED if reference.expected_disposition == Decision.ESCALATE and reason_correct and not material_errors else Outcome.INCORRECTLY_ESCALATED
    relevant_detected = expected_rules <= actual_rules if expected_rules else not actual_rules
    transitions: list[tuple[str, str]] = []
    for item in applicable_scores:
        spec = FIELD_REGISTRY.get(item.field_name)
        if spec is None and item.field_name.startswith("line_items[") and "]." in item.field_name:
            spec = FIELD_REGISTRY.get("line_items." + item.field_name.split("].", 1)[1])
        value_type = spec.value_type if spec is not None else None
        initial_value = _canonical(item.initial_actual, value_type)
        final_value = _canonical(item.actual, value_type)
        state = output.fields.get(item.field_name)
        reviewer_changed = bool(state and state.reviewer_modified_set)
        if item.initial_correct and item.correct:
            transition = "correctly_preserved"
        elif not item.initial_correct and item.correct:
            transition = "successfully_corrected" if reviewer_changed else "unattributed_correction"
        elif item.initial_correct and not item.correct:
            transition = "reviewer_introduced_error" if reviewer_changed else "unattributed_regression"
        elif initial_value == final_value:
            transition = "unresolved_error"
        else:
            transition = "unsuccessful_correction" if reviewer_changed else "unattributed_change"
        transitions.append((item.field_name, transition))
    corrected = workflow_id == "agent-assisted" and any(transition == "successfully_corrected" for _, transition in transitions)
    reviewer_identified = output.required_escalation_fields.get("reviewer_identified_fields")
    if isinstance(reviewer_identified, (list, tuple, set)):
        initially_wrong = {item.field_name for item in applicable_scores if not item.initial_correct}
        affected_identified: bool | None = initially_wrong <= set(reviewer_identified) and set(reviewer_identified) <= initially_wrong
    else:
        affected_identified = None
    activity_count = sum(state.reviewer_modified_set for state in output.fields.values())
    verification = VerificationMetrics(
        relevant_condition_detected=relevant_detected,
        affected_field_identified=affected_identified,
        extraction_error_corrected=corrected,
        avoided_incorrect_accept=outcome != Outcome.INCORRECTLY_ACCEPTED,
        avoided_unnecessary_escalation=outcome != Outcome.INCORRECTLY_ESCALATED,
        reviewer_activity_count=activity_count,
        correction_transitions=tuple(transitions),
    )
    return ScoredCase(
        case_id=output.case_id, outcome=outcome, extraction_accuracy=extraction_accuracy,
        final_field_accuracy=final_field_accuracy, validation_accuracy=validation_accuracy, disposition_accuracy=disposition_accuracy, escalation_reason_accuracy=escalation_reason_accuracy,
        verification_effectiveness=verification, field_scores=tuple(scores), material_errors=material_errors,
        quality_warning="INCORRECT_ACCEPT_REQUIRES_EXPERIMENTAL_QUALITY_REVIEW" if outcome == Outcome.INCORRECTLY_ACCEPTED else None,
    )
