"""Operational deterministic validation of workflow supplied invoice values."""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from .contracts import Decision, EscalationReason, InvoiceInput, LineItem, WorkflowOutput
from ...models import ValidationError
from .rules import PO_THRESHOLD, RuleEvaluation, evaluate_invoice


@dataclass(frozen=True)
class ValidationCheck:
    name: str
    status: str  # passed, failed, not_applicable, unable_to_verify
    detail: str
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidationReport:
    case_id: str
    checks: tuple[ValidationCheck, ...]
    triggered_rules: tuple[str, ...]
    notes: tuple[str, ...]
    values_used: dict[str, Any]
    duration_ms: Decimal
    deterministic_unsafe_to_accept: bool


def validation_report_from_dict(data: dict[str, Any] | None) -> ValidationReport | None:
    if not data:
        return None
    checks = tuple(ValidationCheck(item["name"], item["status"], item["detail"], tuple(item.get("reason_codes", ()))) for item in data.get("checks", ()))
    values = dict(data.get("values_used", {}))
    for key, value in values.items():
        if value is not None:
            try:
                values[key] = Decimal(str(value))
            except (InvalidOperation, ValueError):
                pass
    return ValidationReport(data["case_id"], checks, tuple(data.get("triggered_rules", ())), tuple(data.get("notes", ())), values, Decimal(str(data["duration_ms"])), bool(data.get("deterministic_unsafe_to_accept", False)))


def _value(output: WorkflowOutput, name: str) -> Any:
    state = output.fields.get(name)
    if state is None or state.applicability.value == "waived":
        return None
    if state.reviewer_modified_set:
        return state.reviewer_modified
    return state.validated if state.validated is not None else state.extracted


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def validation_invoice_from_output(source: InvoiceInput, output: WorkflowOutput) -> InvoiceInput:
    """Build rule input from output values only; source supplies case identity."""
    lines = []
    count = int(_value(output, "line_items") or 0)
    for index in range(max(0, count)):
        lines.append(LineItem(
            description=_value(output, f"line_items[{index}].description"),
            quantity=_decimal(_value(output, f"line_items[{index}].quantity")),
            unit_price=_decimal(_value(output, f"line_items[{index}].unit_price")),
            amount=_decimal(_value(output, f"line_items[{index}].amount")),
            item_id=_value(output, f"line_items[{index}].item_id"),
            ordered_quantity=_decimal(_value(output, f"line_items[{index}].ordered_quantity")),
            shipment_quantity=_decimal(_value(output, f"line_items[{index}].shipment_quantity")),
        ))
    documents = _value(output, "supporting_documents")
    if isinstance(documents, str):
        import json
        try: documents = json.loads(documents)
        except json.JSONDecodeError: documents = None
    return InvoiceInput(
        case_id=source.case_id,
        supplier={"name": _value(output, "supplier.name")},
        invoice_id=_value(output, "invoice_id"), invoice_date=_value(output, "invoice_date"),
        due_date=_value(output, "due_date"), line_items=tuple(lines),
        subtotal=_decimal(_value(output, "subtotal")), tax=_decimal(_value(output, "tax")),
        total=_decimal(_value(output, "total")), currency=_value(output, "currency"),
        purchase_order_id=_value(output, "purchase_order_id"),
        supporting_documents=tuple(documents) if isinstance(documents, (list, tuple)) else (),
    )


def _purchase_order_check(source: InvoiceInput, candidate: InvoiceInput) -> ValidationCheck:
    """Apply the PO threshold to source and candidate without permitting threshold evasion."""
    if source.total is None:
        return ValidationCheck("Purchase-order requirement", "unable_to_verify", "Source invoice total is unavailable; purchase-order applicability cannot be established.", (EscalationReason.BUSINESS_RULE_CONFLICT.value,))
    source_required = source.total >= PO_THRESHOLD
    candidate_required = candidate.total is not None and candidate.total >= PO_THRESHOLD
    if not source_required and not candidate_required:
        return ValidationCheck("Purchase-order requirement", "not_applicable", f"Source and candidate totals are below the controlled threshold {PO_THRESHOLD}.")

    source_po = source.purchase_order_id.strip() if isinstance(source.purchase_order_id, str) and source.purchase_order_id.strip() else None
    candidate_po = candidate.purchase_order_id.strip() if isinstance(candidate.purchase_order_id, str) and candidate.purchase_order_id.strip() else None
    if source_po is None:
        if candidate_po is not None:
            return ValidationCheck("Purchase-order requirement", "unable_to_verify", "The candidate supplies a purchase order that is absent from source evidence.", (EscalationReason.FIELD_MISMATCH.value,))
        return ValidationCheck("Purchase-order requirement", "failed", f"Source invoice total meets threshold {PO_THRESHOLD}, but no source-supported purchase order is available.", (EscalationReason.BUSINESS_RULE_CONFLICT.value,))
    if candidate_po is None:
        return ValidationCheck("Purchase-order requirement", "failed", "The applicable source purchase order was not preserved in the candidate output.", (EscalationReason.MISSING_REQUIRED_FIELD.value,))
    if candidate_po != source_po:
        return ValidationCheck("Purchase-order requirement", "unable_to_verify", "The candidate purchase order does not match the source invoice.", (EscalationReason.FIELD_MISMATCH.value,))
    return ValidationCheck("Purchase-order requirement", "passed", f"Source-supported purchase order {source_po} is present.")


def validate_workflow_output(source: InvoiceInput, output: WorkflowOutput) -> tuple[ValidationReport, RuleEvaluation | None]:
    """Run the shared deterministic rules against extracted/reviewer values."""
    started = time.perf_counter_ns()
    try:
        candidate = validation_invoice_from_output(source, output)
    except (ValidationError, TypeError, ValueError):
        duration = Decimal(time.perf_counter_ns() - started) / Decimal("1000000")
        checks = tuple(ValidationCheck(name, "unable_to_verify", "One or more extracted values are malformed or unresolved.") for name in ("Required information", "Line-item arithmetic", "Subtotal, tax and total reconciliation", "Purchase-order requirement", "Partial-shipment evidence"))
        return ValidationReport(source.case_id, checks, (), ("Validation input contains malformed or unresolved values.",), {}, duration, True), None
    evaluation = evaluate_invoice(candidate)
    codes = {reason.value for reason in evaluation.triggered_rules}
    checks: list[ValidationCheck] = []
    required_missing = bool(evaluation.required_fields_missing)
    checks.append(ValidationCheck("Required information", "failed" if required_missing else "passed", ", ".join(evaluation.required_fields_missing) if required_missing else "All applicable required values are present." , (EscalationReason.MISSING_REQUIRED_FIELD.value,) if required_missing else ()))
    line_unknown = any(line.quantity is None or line.unit_price is None or line.amount is None for line in candidate.line_items)
    line_failed = evaluation.line_amount_variance != 0 or evaluation.quantity_discrepancy_amount != 0
    checks.append(ValidationCheck("Line-item arithmetic", "unable_to_verify" if line_unknown else "failed" if line_failed else "passed", "A required line value is unavailable." if line_unknown else f"Calculated subtotal: {evaluation.calculated_subtotal}.", ("ARITHMETIC_DISCREPANCY",) if line_failed else ()))
    totals_unknown = candidate.subtotal is None or candidate.tax is None or candidate.total is None or evaluation.calculated_subtotal is None
    totals_failed = evaluation.subtotal_variance != 0 or evaluation.arithmetic_variance != 0
    checks.append(ValidationCheck("Subtotal, tax and total reconciliation", "unable_to_verify" if totals_unknown else "failed" if totals_failed else "passed", "Required amounts or line calculations are unavailable." if totals_unknown else f"Calculated total: {evaluation.calculated_total}; stated total: {candidate.total}; variance: {evaluation.arithmetic_variance}.", ("ARITHMETIC_DISCREPANCY",) if totals_failed else ()))
    checks.append(_purchase_order_check(source, candidate))
    partial = any(line.shipment_quantity is not None for line in candidate.line_items)
    if not partial:
        checks.append(ValidationCheck("Partial-shipment evidence", "not_applicable", "No partial-shipment quantity was supplied."))
    elif any(line.ordered_quantity is None for line in candidate.line_items if line.shipment_quantity is not None) or not candidate.supporting_documents:
        checks.append(ValidationCheck("Partial-shipment evidence", "unable_to_verify", "Ordered quantity or supporting documentation is unavailable.", tuple(code for code in codes if code in {"MISSING_REQUIRED_FIELD", "MISSING_DOCUMENTATION"})))
    elif codes.intersection({"MISSING_DOCUMENTATION", "FIELD_MISMATCH", "ARITHMETIC_DISCREPANCY"}):
        partial_codes = tuple(sorted(codes.intersection({"MISSING_DOCUMENTATION", "FIELD_MISMATCH", "ARITHMETIC_DISCREPANCY"})))
        checks.append(ValidationCheck("Partial-shipment evidence", "failed", "Shipment quantities or supporting documents do not reconcile.", partial_codes))
    else:
        checks.append(ValidationCheck("Partial-shipment evidence", "passed", "Shipment quantities reconcile with supporting documents."))
    duration = Decimal(time.perf_counter_ns() - started) / Decimal("1000000")
    values = {"subtotal": candidate.subtotal, "tax": candidate.tax, "total": candidate.total, "calculated_subtotal": evaluation.calculated_subtotal, "calculated_total": evaluation.calculated_total, "arithmetic_variance": evaluation.arithmetic_variance, "purchase_order_id": candidate.purchase_order_id}
    po_check = next(check for check in checks if check.name == "Purchase-order requirement")
    unsafe = evaluation.decision == Decision.ESCALATE or po_check.status in {"failed", "unable_to_verify"}
    return ValidationReport(source.case_id, tuple(checks), tuple(code for code in (reason.value for reason in evaluation.triggered_rules)), evaluation.notes, values, duration, unsafe), evaluation
