"""Deterministic Handoff 1 invoice rules and provisional interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Mapping

from .contracts import Decision, EscalationReason, FinancialExposure, InvoiceInput, Outcome, ReferenceAnswer, WorkflowOutput

BUSINESS_RULE_VERSION = "1.2"
EXPOSURE_METHODOLOGY_VERSION = "maximum-material-variance-v1"
CENT = Decimal("0.01")
PO_THRESHOLD = Decimal("1000.00")

# These are proposed only. The governing protocol requires them to be frozen
# before evaluation generation but does not supply the numerical boundaries.
MATCHING_SPECIFICATION = {
    "status": "proposed_pending_researcher_approval",
    "dimensions": ("category", "invoice_total_band", "line_item_count_band", "discrepancy_severity", "affected_field_count", "exception_complexity", "financial_exposure_band"),
    "invoice_total_bands": {"low": ["0.00", "999.99"], "medium": ["1000.00", "4999.99"], "high": ["5000.00", None]},
    "line_item_count_bands": {"single": [1, 1], "few": [2, 4], "many": [5, None]},
    "discrepancy_severity": {"none": "zero unexplained variance", "low": "greater than 0.00 through 10.00", "high": "greater than 10.00"},
    "affected_field_count": {"none": 0, "low": [1, 2], "high": [3, None]},
    "exception_complexity": {"none": 0, "low": 1, "medium": [2, 3], "high": [4, None]},
    "financial_exposure_band": {"none": "0.00", "low": ["0.01", "100.00"], "high": "greater than 100.00", "inapplicable": "no quantified discrepancy or exposure attribute unavailable"},
    "exact_match_dimensions": ("category",),
    "tolerances": {"invoice_total": "same band; pairwise difference no greater than 10% of lower positive total", "line_item_count": "same band and absolute difference no greater than 1", "affected_field_count": "same band and absolute difference no greater than 1", "financial_exposure": "same band when applicable"},
    "rematching": "Regenerate or rematch before execution when any required dimension or tolerance fails; never relax after observing results.",
    "rationale": "Broad predeclared bands preserve comparability while allowing non-identical matched cases. Small bands avoid making workflow populations clones.",
}

PRECEDENCE = (
    EscalationReason.MISSING_REQUIRED_FIELD,
    EscalationReason.MISSING_DOCUMENTATION,
    EscalationReason.AMBIGUOUS_LINE_ITEM,
    EscalationReason.ARITHMETIC_DISCREPANCY,
    EscalationReason.FIELD_MISMATCH,
    EscalationReason.BUSINESS_RULE_CONFLICT,
)


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RuleEvaluation:
    decision: Decision
    primary_reason: EscalationReason | None
    secondary_reasons: tuple[EscalationReason, ...]
    triggered_rules: tuple[EscalationReason, ...]
    calculated_subtotal: Decimal | None
    calculated_total: Decimal | None
    arithmetic_variance: Decimal
    required_fields_missing: tuple[str, ...]
    notes: tuple[str, ...] = ()
    subtotal_variance: Decimal = Decimal("0.00")
    line_amount_variance: Decimal = Decimal("0.00")
    quantity_discrepancy_amount: Decimal = Decimal("0.00")
    line_discrepancy_amount: Decimal = Decimal("0.00")
    identified_discrepancy_amount: Decimal | None = None


def _document_line_records(invoice: InvoiceInput, item_index: int, item_id: str | None) -> list[Mapping[str, object]]:
    records: list[Mapping[str, object]] = []
    for document in invoice.supporting_documents:
        if document.get("type") not in {"partial_shipment", "shipping_receipt"}:
            continue
        line_items = document.get("line_items")
        if isinstance(line_items, list):
            for record in line_items:
                if not isinstance(record, Mapping):
                    continue
                if record.get("item_id") == item_id or (item_id is None and record.get("line_index") == item_index):
                    records.append(record)
        elif item_id is None or document.get("item_id") == item_id:
            records.append(document)
    return records


def evaluate_invoice(invoice: InvoiceInput, *, expected_fields: Mapping[str, object] | None = None) -> RuleEvaluation:
    """Evaluate an invoice while preserving incomplete source information."""
    missing: list[str] = []
    if not invoice.supplier.get("name"): missing.append("supplier.name")
    if not invoice.invoice_id: missing.append("invoice_id")
    if not invoice.invoice_date: missing.append("invoice_date")
    if not invoice.line_items: missing.append("line_items")
    if invoice.currency is None: missing.append("currency")
    if invoice.total is None: missing.append("total")
    if invoice.subtotal is None: missing.append("subtotal")
    if invoice.tax is None: missing.append("tax")
    docs_required = invoice.total is not None and invoice.total >= PO_THRESHOLD and not invoice.purchase_order_id
    if docs_required: missing.append("purchase_order_id")

    line_extensions: list[Decimal] = []
    line_variances: list[Decimal] = []
    quantity_discrepancy = Decimal("0.00")
    line_discrepancy_components: list[Decimal] = []
    triggered: list[EscalationReason] = []
    notes: list[str] = []
    for index, item in enumerate(invoice.line_items):
        for field_name, field_value in (("quantity", item.quantity), ("unit_price", item.unit_price), ("amount", item.amount)):
            if field_value is None:
                missing.append(f"line_items[{index}].{field_name}")
        if item.quantity is None or item.unit_price is None or item.amount is None:
            continue
        extension = money(item.quantity * item.unit_price)
        line_extensions.append(extension)
        line_variances.append(abs(money(item.amount - extension)))
        line_quantity_discrepancy = Decimal("0.00")
        if item.shipment_quantity is not None:
            if item.ordered_quantity is None:
                triggered.append(EscalationReason.MISSING_REQUIRED_FIELD)
                notes.append(f"Line {index}: ordered quantity is required when shipment quantity is supplied.")
            else:
                if item.shipment_quantity > item.ordered_quantity:
                    triggered.append(EscalationReason.BUSINESS_RULE_CONFLICT)
                    notes.append(f"Line {index}: documented shipment exceeds ordered quantity.")
                if item.quantity > item.shipment_quantity:
                    line_quantity_discrepancy = money((item.quantity - item.shipment_quantity) * item.unit_price)
                    quantity_discrepancy += line_quantity_discrepancy
                    triggered.append(EscalationReason.ARITHMETIC_DISCREPANCY)
                    notes.append(f"Line {index}: invoiced quantity exceeds supported shipment quantity.")
                if item.quantity != item.shipment_quantity:
                    triggered.append(EscalationReason.ARITHMETIC_DISCREPANCY)
                    notes.append(f"Line {index}: billed quantity does not reconcile to supported shipment quantity.")
                records = _document_line_records(invoice, index, item.item_id)
                if not records:
                    triggered.append(EscalationReason.MISSING_DOCUMENTATION)
                else:
                    supported = []
                    for record in records:
                        value = record.get("shipment_quantity", record.get("quantity"))
                        if value is not None:
                            supported.append(Decimal(str(value)))
                    if not supported:
                        triggered.append(EscalationReason.MISSING_DOCUMENTATION)
                    elif any(value != item.shipment_quantity for value in supported):
                        triggered.append(EscalationReason.FIELD_MISMATCH)
                        notes.append(f"Line {index}: shipment documents conflict with invoice shipment quantity.")
        line_discrepancy_components.append(max(line_variances[-1], line_quantity_discrepancy))

    line_data_complete = bool(invoice.line_items) and len(line_extensions) == len(invoice.line_items)
    calculated_subtotal = money(sum(line_extensions, Decimal("0"))) if line_data_complete else None
    calculated_total = money(calculated_subtotal + invoice.tax) if calculated_subtotal is not None and invoice.tax is not None else None
    arithmetic = money(invoice.total - calculated_total) if invoice.total is not None and calculated_total is not None else Decimal("0.00")
    subtotal_variance = money(invoice.subtotal - calculated_subtotal) if invoice.subtotal is not None and calculated_subtotal is not None else Decimal("0.00")
    line_amount_variance = money(sum(line_variances, Decimal("0")))
    if any(item.ambiguous or item.description is None for item in invoice.line_items): triggered.append(EscalationReason.AMBIGUOUS_LINE_ITEM)
    if arithmetic != 0 or subtotal_variance != 0 or line_amount_variance != 0:
        triggered.append(EscalationReason.ARITHMETIC_DISCREPANCY)
        notes.append("Reconciliation uses per-line cent rounding, then exact cent-level subtotal/tax/total reconciliation.")
    if any(not document.get("type") for document in invoice.supporting_documents): triggered.append(EscalationReason.MISSING_DOCUMENTATION)
    if expected_fields:
        mismatches = [key for key, expected in expected_fields.items() if getattr(invoice, key, None) != expected]
        if mismatches:
            triggered.append(EscalationReason.FIELD_MISMATCH)
            notes.append("Mismatched fields: " + ", ".join(sorted(mismatches)))
    if missing and any(field != "purchase_order_id" for field in missing): triggered.append(EscalationReason.MISSING_REQUIRED_FIELD)
    if docs_required: triggered.append(EscalationReason.BUSINESS_RULE_CONFLICT)

    unique = [reason for reason in PRECEDENCE if reason in triggered]
    primary = unique[0] if unique else None
    secondary = tuple(reason for reason in unique if reason != primary)
    # Aggregate related arithmetic evidence once: line-level discrepancies take
    # precedence over subtotal/total rollups, preventing double counting.
    line_discrepancy_amount = money(sum(line_discrepancy_components, Decimal("0")))
    calculation_unknown = not line_data_complete or invoice.subtotal is None or invoice.tax is None or invoice.total is None
    if calculation_unknown:
        identified = None
    elif line_discrepancy_amount:
        identified = max(line_discrepancy_amount, abs(subtotal_variance), abs(arithmetic))
    elif subtotal_variance:
        identified = max(abs(subtotal_variance), abs(arithmetic))
    else:
        quantified = abs(arithmetic) + quantity_discrepancy
        # A control failure such as a missing purchase order is not a
        # quantified monetary discrepancy. Preserve that uncertainty rather
        # than reporting a misleading zero exposure.
        identified = quantified if quantified else (None if triggered else Decimal("0.00"))
    return RuleEvaluation(
        decision=Decision.ESCALATE if primary else Decision.ACCEPT,
        primary_reason=primary, secondary_reasons=secondary, triggered_rules=tuple(unique),
        calculated_subtotal=calculated_subtotal, calculated_total=calculated_total,
        arithmetic_variance=arithmetic, subtotal_variance=subtotal_variance,
        line_amount_variance=line_amount_variance, quantity_discrepancy_amount=quantity_discrepancy,
        line_discrepancy_amount=line_discrepancy_amount, identified_discrepancy_amount=(money(identified) if identified is not None else None), required_fields_missing=tuple(missing), notes=tuple(notes),
    )


def calculate_financial_exposure(invoice: InvoiceInput, evaluation: RuleEvaluation, *, unsafe_approval: bool = False, exposure_scope: str = "identified_discrepancy") -> FinancialExposure:
    """Calculate exposure independently of disposition and workflow cost.

    Correct escalations have zero potential exposure. Incorrect approvals expose
    the quantified discrepancy by default. Full invoice value is permitted only
    when the caller explicitly selects ``invoice_value`` for an unquantified
    whole-invoice control failure.
    """
    if exposure_scope not in {"identified_discrepancy", "invoice_value"}:
        raise ValueError("exposure_scope must be identified_discrepancy or invoice_value")
    discrepancy = evaluation.identified_discrepancy_amount
    potential = Decimal("0.00")
    if unsafe_approval:
        if exposure_scope == "invoice_value" and invoice.total is not None:
            potential = invoice.total
        elif invoice.total is not None and discrepancy is not None:
            # Face value is the upper bound for potential loss; the identified
            # amount remains separately reported without being truncated.
            potential = min(discrepancy, invoice.total)
        else:
            potential = None
    elif invoice.total is None or discrepancy is None:
        potential = None
    return FinancialExposure(case_id=invoice.case_id, invoice_total_value=invoice.total, identified_discrepancy_amount=discrepancy, potential_exposure=potential)


def classify_disposition(reference: ReferenceAnswer, output: WorkflowOutput) -> Outcome:
    """Disposition-only Handoff 1 interface; never claim verified correctness.

    This intentionally does not inspect field values or materiality. Handoff 2
    must combine this interface with field-level scoring before reporting any
    verified-correct outcome.
    """
    if output.case_id != reference.case_id:
        raise ValueError("case_id mismatch prevents disposition classification")
    if output.decision == Decision.ACCEPT:
        return Outcome.CORRECTLY_ACCEPTED if reference.expected_disposition == Decision.ACCEPT else Outcome.INCORRECTLY_ACCEPTED
    reasons_match = output.primary_escalation_reason == reference.expected_primary_escalation_reason
    return Outcome.CORRECTLY_ESCALATED if reference.expected_disposition == Decision.ESCALATE and reasons_match else Outcome.INCORRECTLY_ESCALATED
