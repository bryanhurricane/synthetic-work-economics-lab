"""Field-level comparison of workflow values with original invoice evidence."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .contracts import Applicability, FieldState, InvoiceInput, WorkflowOutput
from .rules import PO_THRESHOLD


@dataclass(frozen=True)
class GroundingFinding:
    field_name: str
    status: str  # supported, unsupported, missing, ambiguous, unresolved, not_entered, source_unavailable, not_applicable
    detail: str
    source_value: Any = None
    extracted_value: Any = None


@dataclass(frozen=True)
class GroundingReport:
    case_id: str
    findings: tuple[GroundingFinding, ...]
    duration_ms: Decimal


def grounding_report_from_dict(data: dict[str, Any] | None) -> GroundingReport | None:
    if not data:
        return None
    findings = tuple(GroundingFinding(**{key: item.get(key) for key in ("field_name", "status", "detail", "source_value", "extracted_value")}) for item in data.get("findings", ()))
    return GroundingReport(data["case_id"], findings, Decimal(str(data["duration_ms"])))


def _workflow_value(state: FieldState | None) -> Any:
    if state is None:
        return None
    if state.reviewer_modified_set:
        return state.reviewer_modified
    return state.validated if state.validated is not None else state.extracted


def _normalized(value: Any, kind: str) -> Any:
    if value is None:
        return None
    if kind in {"decimal", "money"}:
        try:
            number = Decimal(str(value).strip())
            if not number.is_finite():
                return ("invalid-number", str(value))
            return number.quantize(Decimal("0.01")) if kind == "money" else number.normalize()
        except (InvalidOperation, ValueError):
            return ("invalid-number", str(value))
    if kind == "date":
        try:
            return date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            return ("invalid-date", str(value))
    if kind == "string":
        # Preserve identifier contents, including leading zeroes. Only trim
        # outside whitespace, as allowed by FIELD_REGISTRY.
        return str(value).strip()
    if kind == "documents":
        def clean(item: Any, key: str | None = None) -> Any:
            if key in {"quantity", "ordered_quantity", "shipment_quantity", "invoiced_quantity", "unit_price", "amount", "subtotal", "tax", "total"}:
                number = _normalized(item, "money" if key in {"unit_price", "amount", "subtotal", "tax", "total"} else "decimal")
                if isinstance(number, tuple) and number[0] == "invalid-number":
                    raise ValueError(f"invalid numeric value at {key}")
                return format(number, "f")
            if key in {"invoice_date", "due_date", "document_date", "shipment_date"}:
                normalized_date = _normalized(item, "date")
                if isinstance(normalized_date, tuple) and normalized_date[0] == "invalid-date":
                    raise ValueError(f"invalid date value at {key}")
                return normalized_date
            if key in {"item_id", "invoice_id", "purchase_order_id", "document_id", "id"} and item is not None:
                return _normalized(item, "string")
            if isinstance(item, dict):
                return {str(child_key): clean(val, str(child_key)) for child_key, val in sorted(item.items(), key=lambda pair: str(pair[0]))}
            if isinstance(item, (list, tuple)):
                normalized = [clean(part) for part in item]
                if all(isinstance(part, dict) for part in normalized):
                    normalized.sort(key=lambda part: json.dumps(part, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                return normalized
            if isinstance(item, Decimal):
                return format(item, "f")
            return item
        try:
            return json.dumps(clean(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (TypeError, ValueError):
            return ("invalid-documents", type(value).__name__)
    return value


def documents_match(left: Any, right: Any) -> bool:
    """Compare document evidence canonically, never treating invalid sentinels as matches."""
    normalized = (_normalized(left, "documents"), _normalized(right, "documents"))
    if any(isinstance(value, tuple) and value and value[0] == "invalid-documents" for value in normalized):
        return False
    return normalized[0] == normalized[1]


def _finding(source: InvoiceInput, output: WorkflowOutput, name: str, source_value: Any, kind: str, *, ambiguous: bool = False, conditional: bool = False) -> GroundingFinding:
    state = output.fields.get(name)
    source_state = source.field_states.get(name)
    extracted = _workflow_value(state)
    if name != "purchase_order_id" and source_state is not None and source_state.applicability == Applicability.WAIVED:
        return GroundingFinding(name, "not_applicable", source_state.reason or "Source contract waives this field for the case.", source_value, extracted)
    if name != "purchase_order_id" and state is not None and state.applicability == Applicability.WAIVED:
        return GroundingFinding(name, "not_applicable", state.reason or "Field waived for this case.", source_value, extracted)
    if ambiguous:
        return GroundingFinding(name, "ambiguous", "Original source marks this value as ambiguous; retain it for human resolution.", source_value, extracted)
    if name == "purchase_order_id" and conditional and source_value is None and extracted is None:
        return GroundingFinding(name, "not_applicable", "The optional purchase-order field is absent from source evidence and the controlled threshold does not apply.", None, None)
    if source_state is not None and source_state.unresolved and source_value is None:
        return GroundingFinding(name, "source_unavailable", str(source_state.unresolved), source_value, extracted)
    if state is None:
        return GroundingFinding(name, "missing", "Workflow output contains no state for this source field.", source_value, None)
    if extracted is None:
        if state.unresolved:
            if state.unresolved == "not entered by reviewer":
                detail = "The reviewer has not entered this value yet. The original source provides no value." if source_value is None else "The reviewer has not entered a value that can be checked against the source."
                return GroundingFinding(name, "not_entered", detail, source_value, None)
            return GroundingFinding(name, "unresolved", str(state.unresolved), source_value, None)
        if source_value is None:
            return GroundingFinding(name, "not_applicable" if conditional else "source_unavailable", "The original invoice does not provide this value.", None, None)
        return GroundingFinding(name, "missing", "The source contains a value but the workflow did not supply one.", source_value, None)
    if source_value is None:
        return GroundingFinding(name, "unsupported", "The workflow supplied a value with no corresponding source evidence.", None, extracted)
    normalized_source = _normalized(source_value, kind)
    normalized_extracted = _normalized(extracted, kind)
    if kind == "documents" and any(isinstance(item, tuple) and item[0] == "invalid-documents" for item in (normalized_source, normalized_extracted)):
        return GroundingFinding(name, "unsupported", "Supporting-document data contains values that cannot be compared canonically.", source_value, extracted)
    matches = normalized_source == normalized_extracted
    if matches:
        return GroundingFinding(name, "supported", "Workflow value matches the corresponding source evidence.", source_value, extracted)
    return GroundingFinding(name, "unsupported", "Workflow value differs from the corresponding source evidence.", source_value, extracted)


def ground_workflow_output(source: InvoiceInput, output: WorkflowOutput) -> GroundingReport:
    """Compare output fields with source evidence without modifying either.

    This function deliberately accepts no reference-answer parameter and never
    fills workflow fields from the invoice.
    """
    if source.case_id != output.case_id:
        raise ValueError("source invoice and workflow output case IDs must match")
    started = time.perf_counter_ns()
    pairs = (
        ("supplier.name", source.supplier.get("name"), "string", False),
        ("invoice_id", source.invoice_id, "string", False),
        ("invoice_date", source.invoice_date, "date", False),
        ("due_date", source.due_date, "date", True),
        ("line_items", len(source.line_items), "decimal", False),
        ("subtotal", source.subtotal, "money", False),
        ("tax", source.tax, "money", False),
        ("total", source.total, "money", False),
        ("currency", source.currency, "string", False),
        ("purchase_order_id", source.purchase_order_id, "string", source.total is not None and source.total < PO_THRESHOLD),
        ("supporting_documents", source.supporting_documents, "documents", not any(line.shipment_quantity is not None for line in source.line_items)),
    )
    findings = [_finding(source, output, name, value, kind, conditional=conditional) for name, value, kind, conditional in pairs]
    for index, line in enumerate(source.line_items):
        for name, value, kind, conditional in (
            ("description", line.description, "string", False),
            ("quantity", line.quantity, "decimal", False),
            ("unit_price", line.unit_price, "money", False),
            ("amount", line.amount, "money", False),
            ("item_id", line.item_id, "string", True),
            ("ordered_quantity", line.ordered_quantity, "decimal", line.shipment_quantity is None),
            ("shipment_quantity", line.shipment_quantity, "decimal", True),
            ("ambiguous", line.ambiguous, "boolean", False),
        ):
            field_name = f"line_items[{index}].{name}"
            # Older output contracts may omit the ambiguity field. Preserve
            # that as unavailable evidence rather than infer a false value.
            if name == "ambiguous" and field_name not in output.fields:
                findings.append(GroundingFinding(field_name, "source_unavailable", "Ambiguity was not retained in this historical output contract.", value, None))
                continue
            findings.append(_finding(source, output, field_name, value, kind, ambiguous=line.ambiguous and name == "description", conditional=conditional))
    duration = Decimal(time.perf_counter_ns() - started) / Decimal("1000000")
    return GroundingReport(source.case_id, tuple(findings), duration)
