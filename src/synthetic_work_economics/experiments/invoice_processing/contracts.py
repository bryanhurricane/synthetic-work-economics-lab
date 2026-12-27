"""Versioned contracts for the controlled invoice experiment.

The contracts distinguish a malformed experimental record from an incomplete
invoice. An incomplete invoice is structurally valid and can therefore reach
the deterministic rule engine and receive an escalation reason.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Mapping

from ...models import ValidationError, to_non_negative_decimal

CONTRACT_VERSION = "1.0"


class _TextEnum(str, Enum):
    def __str__(self) -> str:
        return self.value


class FieldClassification(_TextEnum):
    REQUIRED = "required"
    CONDITIONALLY_REQUIRED = "conditionally_required"


class Applicability(_TextEnum):
    APPLICABLE = "applicable"
    WAIVED = "waived"


class Decision(_TextEnum):
    ACCEPT = "Accept"
    ESCALATE = "Escalate"


class EscalationReason(_TextEnum):
    MISSING_REQUIRED_FIELD = "MISSING_REQUIRED_FIELD"
    MISSING_DOCUMENTATION = "MISSING_DOCUMENTATION"
    AMBIGUOUS_LINE_ITEM = "AMBIGUOUS_LINE_ITEM"
    ARITHMETIC_DISCREPANCY = "ARITHMETIC_DISCREPANCY"
    FIELD_MISMATCH = "FIELD_MISMATCH"
    BUSINESS_RULE_CONFLICT = "BUSINESS_RULE_CONFLICT"


class Outcome(_TextEnum):
    CORRECTLY_ACCEPTED = "correctly_accepted"
    CORRECTLY_ESCALATED = "correctly_escalated"
    INCORRECTLY_ACCEPTED = "incorrectly_accepted"
    INCORRECTLY_ESCALATED = "incorrectly_escalated"


VALID_EVENT_TYPES = frozenset({
    "input_received", "extraction_completed", "validation_completed", "review_started",
    "correction", "verification", "escalation", "disposition", "execution_error",
    "model_execution_started", "model_execution_completed", "model_execution_failed",
    "recommendation_recorded", "human_review_started", "human_verification",
    "final_disposition", "case_completed", "failure_handled", "deterministic_validation", "source_grounding",
})
VALID_PROCESSING_STATUSES = frozenset({"completed", "in_progress", "failed", "unavailable"})


@dataclass(frozen=True)
class FieldSpec:
    """The shared registry entry used by input, output, reference, and scoring."""

    name: str
    value_type: str
    classification: FieldClassification
    applicability_condition: str
    material_to_acceptance: bool
    permitted_normalization: tuple[str, ...]
    waiver_condition: str
    escalation_preservation: str


FIELD_REGISTRY: Mapping[str, FieldSpec] = {
    "supplier.name": FieldSpec("supplier.name", "string", FieldClassification.REQUIRED, "always", True, ("trim surrounding whitespace",), "source genuinely lacks supplier identity", "preserve extracted supplier identity or unresolved reason"),
    "invoice_id": FieldSpec("invoice_id", "string", FieldClassification.REQUIRED, "always", True, ("trim surrounding whitespace",), "source genuinely lacks invoice identifier", "preserve known identifier or unresolved reason"),
    "invoice_date": FieldSpec("invoice_date", "date", FieldClassification.REQUIRED, "always", True, ("ISO date normalization",), "source genuinely lacks an unambiguous invoice date", "preserve source date text and unresolved reason"),
    "due_date": FieldSpec("due_date", "date", FieldClassification.CONDITIONALLY_REQUIRED, "when present in source", False, ("ISO date normalization",), "not present in source", "preserve when present; do not invent"),
    "line_items": FieldSpec("line_items", "array[line_item]", FieldClassification.REQUIRED, "always", True, (), "source contains no interpretable line-item information", "preserve all available line-item evidence"),
    "line_items.description": FieldSpec("line_items.description", "string", FieldClassification.REQUIRED, "for every available line item", True, ("trim surrounding whitespace",), "description is genuinely absent or ambiguous", "preserve source description and ambiguity"),
    "line_items.quantity": FieldSpec("line_items.quantity", "decimal", FieldClassification.REQUIRED, "for every available line item", True, ("decimal normalization",), "quantity is absent or ambiguous in source", "preserve known quantity or unresolved reason"),
    "line_items.unit_price": FieldSpec("line_items.unit_price", "money", FieldClassification.REQUIRED, "for every available line item", True, ("cent rounding for calculation only",), "unit price is absent or ambiguous in source", "preserve known price or unresolved reason"),
    "line_items.amount": FieldSpec("line_items.amount", "money", FieldClassification.REQUIRED, "for every available line item", True, ("cent rounding for calculation only",), "amount is absent or ambiguous in source", "preserve known amount or unresolved reason"),
    "line_items.ambiguous": FieldSpec("line_items.ambiguous", "boolean", FieldClassification.REQUIRED, "for every available line item", True, (), "source description is genuinely ambiguous", "preserve source ambiguity for human resolution"),
    "line_items.item_id": FieldSpec("line_items.item_id", "string", FieldClassification.REQUIRED, "when present in a line item", False, ("trim surrounding whitespace",), "item identifier is not present in source", "preserve known identifier or unresolved reason"),
    "line_items.ordered_quantity": FieldSpec("line_items.ordered_quantity", "decimal", FieldClassification.REQUIRED, "when present or required to validate a shipment", True, ("decimal normalization",), "ordered quantity is not present in source", "preserve known quantity or unresolved reason"),
    "line_items.shipment_quantity": FieldSpec("line_items.shipment_quantity", "decimal", FieldClassification.REQUIRED, "when present in a partial-shipment context", True, ("decimal normalization",), "shipment quantity is not present in source", "preserve known quantity or unresolved reason"),
    "subtotal": FieldSpec("subtotal", "money", FieldClassification.REQUIRED, "when invoice provides subtotal", True, ("cent rounding",), "subtotal is absent in source", "preserve known subtotal or unresolved reason"),
    "tax": FieldSpec("tax", "money", FieldClassification.REQUIRED, "when invoice provides tax", True, ("cent rounding",), "tax is absent in source", "preserve known tax or unresolved reason"),
    "total": FieldSpec("total", "money", FieldClassification.REQUIRED, "always when invoice presents a payable amount", True, ("cent rounding",), "total is absent in source", "preserve known total or unresolved reason"),
    "currency": FieldSpec("currency", "ISO-4217 code", FieldClassification.REQUIRED, "when monetary values are present", True, ("uppercase ISO code",), "currency is genuinely unavailable", "preserve source currency or unresolved reason"),
    "purchase_order_id": FieldSpec("purchase_order_id", "string", FieldClassification.CONDITIONALLY_REQUIRED, "invoice total at or above $1,000", True, ("trim surrounding whitespace",), "threshold condition cannot be established from source", "preserve known PO or unresolved reason"),
    "supporting_documents": FieldSpec("supporting_documents", "array[document]", FieldClassification.CONDITIONALLY_REQUIRED, "when a rule requires supporting evidence", True, (), "required evidence is genuinely unavailable", "preserve document references and missing-documentation reason"),
}


def field_registry_contract() -> dict[str, dict[str, Any]]:
    """Serialize the shared applicability/materiality policy for all consumers."""
    return {
        name: {
            "type": spec.value_type,
            "classification": spec.classification.value,
            "applicability_condition": spec.applicability_condition,
            "material_to_acceptance": spec.material_to_acceptance,
            "permitted_normalization": list(spec.permitted_normalization),
            "waiver_condition": spec.waiver_condition,
            "escalation_preservation": spec.escalation_preservation,
        }
        for name, spec in FIELD_REGISTRY.items()
    }


def _text(value: Any, name: str, *, allow_none: bool = False) -> str | None:
    if value is None and allow_none:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{name} must be a non-empty string or null when incomplete")
    return value


def _date(value: Any, name: str, *, allow_none: bool = False) -> str | None:
    value = _text(value, name, allow_none=allow_none)
    if value is None:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(f"{name} must be an ISO-8601 date") from exc
    return value


def _money(value: Any, name: str, *, allow_none: bool = False) -> Decimal | None:
    if value is None and allow_none:
        return None
    result = to_non_negative_decimal(value, name)
    if result.as_tuple().exponent < -2:
        raise ValidationError(f"{name} must have at most two decimal places")
    return result


@dataclass(frozen=True)
class FieldState:
    """One field under the shared classification contract."""

    classification: FieldClassification
    applicability: Applicability = Applicability.APPLICABLE
    extracted: Any = None
    validated: Any = None
    unresolved: Any = None
    reviewer_modified: Any = None
    reviewer_modified_set: bool = False
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.applicability == Applicability.WAIVED and not self.reason:
            raise ValidationError("waived fields require a case-level reason")
        if self.applicability == Applicability.APPLICABLE and self.reason == "waived":
            raise ValidationError("waived reason requires waived applicability")


@dataclass(frozen=True)
class LineItem:
    description: str | None
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None
    item_id: str | None = None
    ordered_quantity: Decimal | None = None
    shipment_quantity: Decimal | None = None
    ambiguous: bool = False

    def __post_init__(self) -> None:
        if self.description is not None and not self.description.strip():
            raise ValidationError("line item description must be non-empty when supplied")
        for name in ("quantity", "unit_price", "amount", "ordered_quantity", "shipment_quantity"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, to_non_negative_decimal(value, f"line_items.{name}"))
        if not isinstance(self.ambiguous, bool):
            raise ValidationError("line_items.ambiguous must be boolean")


@dataclass(frozen=True)
class InvoiceInput:
    case_id: str
    supplier: Mapping[str, Any]
    invoice_id: str | None
    invoice_date: str | None
    line_items: tuple[LineItem, ...]
    subtotal: Decimal | None
    tax: Decimal | None
    total: Decimal | None
    currency: str | None
    purchase_order_id: str | None = None
    due_date: str | None = None
    supporting_documents: tuple[Mapping[str, Any], ...] = ()
    field_states: Mapping[str, FieldState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _text(self.case_id, "case_id")
        _text(self.invoice_id, "invoice_id", allow_none=True)
        _date(self.invoice_date, "invoice_date", allow_none=True)
        _date(self.due_date, "due_date", allow_none=True)
        if not isinstance(self.supplier, Mapping):
            raise ValidationError("supplier must be an object")
        if not isinstance(self.line_items, tuple):
            raise ValidationError("line_items must be a tuple of line items")
        for name in ("subtotal", "tax", "total"):
            object.__setattr__(self, name, _money(getattr(self, name), name, allow_none=True))
        if self.currency is not None:
            _text(self.currency, "currency")
        validate_field_states(self.field_states)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "InvoiceInput":
        required = ("case_id", "supplier", "invoice_id", "invoice_date", "line_items", "subtotal", "tax", "total", "currency")
        _require(data, required, "invoice_input")
        if not isinstance(data["line_items"], list):
            raise ValidationError("line_items must be an array; use [] for a structurally valid incomplete invoice")
        return cls(
            case_id=data["case_id"], supplier=data["supplier"], invoice_id=data["invoice_id"],
            invoice_date=data["invoice_date"], due_date=data.get("due_date"),
            line_items=tuple(_line_item_from_dict(item) for item in data["line_items"]),
            subtotal=data["subtotal"], tax=data["tax"], total=data["total"], currency=data["currency"],
            purchase_order_id=data.get("purchase_order_id"),
            supporting_documents=tuple(_document_from_dict(item) for item in data.get("supporting_documents", ())),
            field_states={key: (value if isinstance(value, FieldState) else field_state_from_dict(value)) for key, value in data.get("field_states", {}).items()},
        )


@dataclass(frozen=True)
class WorkflowOutput:
    case_id: str
    workflow_id: str
    fields: Mapping[str, FieldState]
    validation_results: tuple[str, ...]
    discrepancy_indicators: tuple[str, ...]
    decision: Decision
    primary_escalation_reason: EscalationReason | None = None
    secondary_escalation_reasons: tuple[EscalationReason, ...] = ()
    required_escalation_fields: Mapping[str, Any] = field(default_factory=dict)
    processing_status: str = "completed"
    failure_type: str | None = None

    def __post_init__(self) -> None:
        _text(self.case_id, "case_id"); _text(self.workflow_id, "workflow_id")
        if self.processing_status not in VALID_PROCESSING_STATUSES:
            raise ValidationError("invalid processing_status")
        validate_field_states(self.fields)
        if self.decision == Decision.ACCEPT and (self.primary_escalation_reason or self.secondary_escalation_reasons):
            raise ValidationError("Accept output cannot contain escalation reasons")
        if len(self.secondary_escalation_reasons) != len(set(self.secondary_escalation_reasons)):
            raise ValidationError("secondary escalation reasons must be unique")
        if self.primary_escalation_reason is not None and self.primary_escalation_reason in self.secondary_escalation_reasons:
            raise ValidationError("primary escalation reason cannot also be secondary")
        if self.processing_status == "failed" and not self.failure_type:
            raise ValidationError("failed workflow output requires failure_type")
        if self.decision == Decision.ESCALATE and self.primary_escalation_reason is None and self.processing_status != "failed":
            raise ValidationError("Escalate output requires a primary escalation reason")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WorkflowOutput":
        _require(data, ("case_id", "workflow_id", "fields", "decision", "processing_status"), "workflow_output")
        return cls(
            case_id=data["case_id"], workflow_id=data["workflow_id"],
            fields={key: field_state_from_dict(value) for key, value in data["fields"].items()},
            validation_results=tuple(data.get("validation_results", ())),
            discrepancy_indicators=tuple(data.get("discrepancy_indicators", ())),
            decision=Decision(data["decision"]), processing_status=data["processing_status"],
            primary_escalation_reason=(EscalationReason(data["primary_escalation_reason"]) if data.get("primary_escalation_reason") else None),
            secondary_escalation_reasons=tuple(EscalationReason(v) for v in data.get("secondary_escalation_reasons", ())),
            required_escalation_fields=data.get("required_escalation_fields", {}), failure_type=data.get("failure_type"),
        )


@dataclass(frozen=True)
class ReferenceAnswer:
    case_id: str
    expected_source_values: Mapping[str, Any]
    field_classifications: Mapping[str, FieldState]
    expected_validation_results: tuple[str, ...]
    expected_business_rule_triggers: tuple[str, ...]
    expected_primary_escalation_reason: EscalationReason | None
    expected_secondary_escalation_reasons: tuple[EscalationReason, ...]
    expected_disposition: Decision
    financial_attributes: Mapping[str, Any]

    def __post_init__(self) -> None:
        _text(self.case_id, "case_id")
        validate_field_states(self.field_classifications)
        if self.expected_disposition == Decision.ACCEPT and self.expected_primary_escalation_reason is not None:
            raise ValidationError("accepted reference cannot have a primary escalation reason")
        if self.expected_disposition == Decision.ESCALATE and self.expected_primary_escalation_reason is None:
            raise ValidationError("escalated reference requires a primary escalation reason")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ReferenceAnswer":
        _require(data, ("case_id", "expected_source_values", "field_classifications", "expected_validation_results", "expected_business_rule_triggers", "expected_disposition", "financial_attributes"), "reference_answer")
        return cls(
            case_id=data["case_id"], expected_source_values=data["expected_source_values"],
            field_classifications={key: field_state_from_dict(value) for key, value in data["field_classifications"].items()},
            expected_validation_results=tuple(data["expected_validation_results"]),
            expected_business_rule_triggers=tuple(data["expected_business_rule_triggers"]),
            expected_primary_escalation_reason=(EscalationReason(data["expected_primary_escalation_reason"]) if data.get("expected_primary_escalation_reason") else None),
            expected_secondary_escalation_reasons=tuple(EscalationReason(v) for v in data.get("expected_secondary_escalation_reasons", ())),
            expected_disposition=Decision(data["expected_disposition"]), financial_attributes=data["financial_attributes"],
        )


@dataclass(frozen=True)
class EventLog:
    case_id: str
    workflow_id: str
    event_type: str
    timestamp_utc: str
    processing_duration_ms: Decimal | None = None
    active_human_effort_ms: Decimal | None = None
    model_execution_duration_ms: Decimal | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    inference_cost: Decimal | None = None
    retry_count: int = 0
    corrections: int = 0
    validation_corrections: int = 0
    disposition_changes: int = 0
    escalation_reason_changes: int = 0
    verification_events: int = 0
    escalation_events: int = 0
    final_disposition: Decision | None = None
    scored_outcome: Outcome | None = None

    def __post_init__(self) -> None:
        _text(self.case_id, "case_id"); _text(self.workflow_id, "workflow_id"); _text(self.event_type, "event_type")
        if self.event_type not in VALID_EVENT_TYPES: raise ValidationError("invalid event_type")
        try: parsed = datetime.fromisoformat(self.timestamp_utc.replace("Z", "+00:00"))
        except ValueError as exc: raise ValidationError("timestamp_utc must be ISO-8601") from exc
        if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
            raise ValidationError("timestamp_utc must be timezone-aware UTC")
        for name in ("processing_duration_ms", "active_human_effort_ms", "model_execution_duration_ms", "inference_cost"):
            value = getattr(self, name)
            if value is not None: object.__setattr__(self, name, to_non_negative_decimal(value, name))
        for name in ("input_tokens", "output_tokens", "retry_count", "corrections", "verification_events", "escalation_events"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
                raise ValidationError(f"{name} must be a non-negative integer")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "EventLog":
        _require(data, ("case_id", "workflow_id", "event_type", "timestamp_utc"), "event_log")
        return cls(**{key: data[key] for key in data if key != "schema_version"})


@dataclass(frozen=True)
class DatasetManifest:
    dataset_id: str
    case_ids: tuple[str, ...]
    category: Mapping[str, str]
    matching_attributes: Mapping[str, Mapping[str, Any]]
    matching_relationships: Mapping[str, str]
    workflow_assignment: Mapping[str, str]
    block_assignment: Mapping[str, str]
    presentation_order: Mapping[str, int]
    generation_metadata: Mapping[str, Any]
    top_level_category: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _text(self.dataset_id, "dataset_id")
        if not self.case_ids or any(not isinstance(case_id, str) or not case_id for case_id in self.case_ids): raise ValidationError("case_ids must contain non-empty strings")
        if len(self.case_ids) != len(set(self.case_ids)): raise ValidationError("case_ids must be unique")
        case_set = set(self.case_ids)
        for name, mapping in (("category", self.category), ("matching_attributes", self.matching_attributes), ("workflow_assignment", self.workflow_assignment), ("block_assignment", self.block_assignment), ("presentation_order", self.presentation_order)):
            if set(mapping) != case_set: raise ValidationError(f"{name} must cover exactly case_ids")
        for name, mapping in (("category", self.category), ("workflow_assignment", self.workflow_assignment), ("block_assignment", self.block_assignment)):
            if any(not isinstance(value, str) or not value for value in mapping.values()): raise ValidationError(f"{name} values must be non-empty strings")
        if set(self.matching_relationships) - case_set or any(match not in case_set or case_id == match for case_id, match in self.matching_relationships.items()):
            raise ValidationError("matching relationships must reference distinct known case IDs")
        if not self.top_level_category:
            operational_to_top = {
                "routine": "routine", "benign_discrepancy": "discrepancy_signals",
                "material_discrepancy": "discrepancy_signals", "exception": "exceptions",
            }
            if any(value not in operational_to_top for value in self.category.values()):
                raise ValidationError("cannot derive top-level category for an unknown operational case type")
            object.__setattr__(self, "top_level_category", {case: operational_to_top[value] for case, value in self.category.items()})
        if set(self.top_level_category) != case_set or any(value not in {"routine", "discrepancy_signals", "exceptions"} for value in self.top_level_category.values()):
            raise ValidationError("top_level_category must classify every case as routine, discrepancy_signals, or exceptions")
        if any(not isinstance(v, int) or v < 1 for v in self.presentation_order.values()):
            raise ValidationError("presentation_order values must be positive integers")
        groups: dict[tuple[str, str], list[int]] = {}
        for case_id, order in self.presentation_order.items():
            groups.setdefault((self.workflow_assignment[case_id], self.block_assignment[case_id]), []).append(order)
        if any(len(orders) != len(set(orders)) for orders in groups.values()):
            raise ValidationError("presentation_order must be unique within each workflow-block combination")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "DatasetManifest":
        _require(data, ("dataset_id", "case_ids", "category", "matching_attributes", "matching_relationships", "workflow_assignment", "block_assignment", "presentation_order", "generation_metadata"), "dataset_manifest")
        return cls(
            dataset_id=data["dataset_id"], case_ids=tuple(data["case_ids"]), category=data["category"],
            matching_attributes=data["matching_attributes"], matching_relationships=data["matching_relationships"],
            workflow_assignment=data["workflow_assignment"], block_assignment=data["block_assignment"],
            presentation_order=data["presentation_order"], generation_metadata=data["generation_metadata"],
            top_level_category=data.get("top_level_category", {}),
        )


@dataclass(frozen=True)
class FinancialExposure:
    case_id: str
    invoice_total_value: Decimal | None
    identified_discrepancy_amount: Decimal | None
    potential_exposure: Decimal | None
    realized_loss: Decimal | None = None
    downstream_detection: bool | None = None
    downstream_detection_status: str = "unknown"

    def __post_init__(self) -> None:
        _text(self.case_id, "case_id")
        for name in ("invoice_total_value", "identified_discrepancy_amount", "potential_exposure", "realized_loss"):
            value = getattr(self, name)
            if value is not None: object.__setattr__(self, name, _money(value, name))
        if self.potential_exposure is not None and self.invoice_total_value is not None and self.potential_exposure > self.invoice_total_value: raise ValidationError("potential_exposure cannot exceed invoice_total_value")
        if self.downstream_detection_status not in {"detected", "not_detected", "unknown"}: raise ValidationError("invalid downstream_detection_status")
        if self.downstream_detection is not None and self.downstream_detection != (self.downstream_detection_status == "detected"):
            raise ValidationError("downstream_detection conflicts with downstream_detection_status")

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FinancialExposure":
        _require(data, ("case_id", "invoice_total_value", "identified_discrepancy_amount", "potential_exposure", "downstream_detection_status"), "financial_exposure")
        return cls(**{key: data[key] for key in data if key != "schema_version"})


def field_state_from_dict(data: Mapping[str, Any]) -> FieldState:
    _require(data, ("classification", "applicability"), "field_state")
    return FieldState(
        classification=FieldClassification(data["classification"]), applicability=Applicability(data["applicability"]),
        extracted=data.get("extracted"), validated=data.get("validated"), unresolved=data.get("unresolved"),
        reviewer_modified=data.get("reviewer_modified"), reviewer_modified_set=bool(data.get("reviewer_modified_set", False)), reason=data.get("reason"),
    )


def validate_field_states(states: Mapping[str, FieldState]) -> None:
    if not isinstance(states, Mapping): raise ValidationError("field states must be an object")
    registry_names = set(FIELD_REGISTRY)
    resolved_names = {name if name in registry_names else ("line_items." + name.split(".", 1)[1]) if name.startswith("line_items[") and "." in name else name for name in states}
    unknown = resolved_names - registry_names
    if unknown: raise ValidationError(f"unknown field registry entries: {sorted(unknown)}")
    for name, state in states.items():
        if not isinstance(state, FieldState): raise ValidationError(f"{name} must be a FieldState")
        registry_name = name if name in registry_names else "line_items." + name.split(".", 1)[1]
        if state.classification != FIELD_REGISTRY[registry_name].classification: raise ValidationError(f"{name} has classification inconsistent with registry")


def _line_item_from_dict(data: Mapping[str, Any]) -> LineItem:
    if not isinstance(data, Mapping): raise ValidationError("line item must be an object")
    return LineItem(description=data.get("description"), quantity=data.get("quantity"), unit_price=data.get("unit_price"), amount=data.get("amount"), item_id=data.get("item_id"), ordered_quantity=data.get("ordered_quantity"), shipment_quantity=data.get("shipment_quantity"), ambiguous=data.get("ambiguous", False))


def _document_from_dict(data: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(data, Mapping): raise ValidationError("supporting document must be an object")
    return dict(data)


def _require(data: Mapping[str, Any], names: tuple[str, ...], context: str) -> None:
    if not isinstance(data, Mapping): raise ValidationError(f"{context} must be an object")
    missing = [name for name in names if name not in data]
    if missing: raise ValidationError(f"Missing required {context} fields: {', '.join(missing)}")


def contract_to_dict(value: Any) -> dict[str, Any]:
    """Serialize a contract with schema version and precision-preserving strings."""
    def convert(item: Any) -> Any:
        if isinstance(item, Enum): return item.value
        if isinstance(item, Decimal): return format(item, "f")
        if isinstance(item, Mapping): return {str(k): convert(v) for k, v in item.items()}
        if isinstance(item, (tuple, list)): return [convert(v) for v in item]
        if hasattr(item, "__dataclass_fields__"):
            result = {k: convert(v) for k, v in asdict(item).items()}
            result["schema_version"] = CONTRACT_VERSION
            return result
        return item
    return convert(value)


def contract_from_dict(kind: str, data: Mapping[str, Any]) -> Any:
    """Deserialize any of the six versioned contract kinds."""
    parsers = {"invoice_input": InvoiceInput.from_dict, "workflow_output": WorkflowOutput.from_dict, "reference_answer": ReferenceAnswer.from_dict, "event_log": EventLog.from_dict, "dataset_manifest": DatasetManifest.from_dict, "financial_exposure": FinancialExposure.from_dict}
    if kind not in parsers: raise ValidationError(f"unknown contract kind: {kind}")
    if data.get("schema_version", CONTRACT_VERSION) != CONTRACT_VERSION: raise ValidationError("unsupported schema_version")
    return parsers[kind](data)


def validate_evaluation_manifest(manifest: DatasetManifest) -> None:
    """Validate the 24-case ABBA design without generating evaluation data.

    Categories and outcomes are protected manifest metadata. The case IDs and
    workflow assignments shown to a reviewer must be exported separately.
    """
    from .matching import matching_attributes_match

    if len(manifest.case_ids) != 24:
        raise ValidationError("evaluation manifest must contain exactly 24 cases")
    if len(set(manifest.case_ids)) != 24:
        raise ValidationError("evaluation manifest case identifiers must be unique")
    case_set = set(manifest.case_ids)
    for name, values in (
        ("category", manifest.category),
        ("matching attributes", manifest.matching_attributes),
        ("workflow assignment", manifest.workflow_assignment),
        ("block assignment", manifest.block_assignment),
        ("presentation order", manifest.presentation_order),
    ):
        if set(values) != case_set:
            raise ValidationError(f"evaluation {name} must define every case exactly once")
    categories = ("routine", "benign_discrepancy", "material_discrepancy", "exception")
    blocks = {"block-1": "manual", "block-2": "agent-assisted", "block-3": "agent-assisted", "block-4": "manual"}
    if set(manifest.category.values()) != set(categories):
        raise ValidationError("evaluation manifest requires routine, benign-discrepancy, material-discrepancy, and exception categories")
    expected_category_totals = {"routine": 8, "benign_discrepancy": 4, "material_discrepancy": 4, "exception": 8}
    if any(sum(category == value for value in manifest.category.values()) != count for category, count in expected_category_totals.items()):
        raise ValidationError("evaluation manifest category totals do not match the 24-case protocol")
    expected_top_level_totals = {"routine": 8, "discrepancy_signals": 8, "exceptions": 8}
    if any(sum(value == name for value in manifest.top_level_category.values()) != count for name, count in expected_top_level_totals.items()):
        raise ValidationError("evaluation manifest top-level category totals do not match the approved hierarchy")
    category_parent = {"routine": "routine", "benign_discrepancy": "discrepancy_signals", "material_discrepancy": "discrepancy_signals", "exception": "exceptions"}
    for case_id, operational in manifest.category.items():
        if manifest.top_level_category[case_id] != category_parent[operational]:
            raise ValidationError("top-level category disagrees with operational case type")
    for case_id in manifest.case_ids:
        attrs = manifest.matching_attributes[case_id]
        if attrs.get("category") != manifest.category[case_id]:
            raise ValidationError("matching metadata category must agree with the manifest category")
        if not isinstance(attrs.get("discrepancy_subtype"), str) or not attrs["discrepancy_subtype"]:
            raise ValidationError("matching metadata requires a discrepancy subtype")
    if set(manifest.block_assignment.values()) != set(blocks):
        raise ValidationError("evaluation manifest requires the four ABBA blocks")
    if manifest.workflow_assignment != {case_id: blocks[manifest.block_assignment[case_id]] for case_id in manifest.case_ids}:
        raise ValidationError("workflow assignments must follow the manual-agent-agent-manual block sequence")
    if any(sum(manifest.workflow_assignment[case_id] == workflow for case_id in manifest.case_ids) != 12 for workflow in set(blocks.values())):
        raise ValidationError("each evaluation workflow must have 12 cases")

    if set(manifest.matching_relationships) != set(manifest.case_ids):
        raise ValidationError("every evaluation case must have exactly one matched partner")
    pairs: set[tuple[str, str]] = set()
    for case_id, partner_id in manifest.matching_relationships.items():
        if manifest.matching_relationships.get(partner_id) != case_id:
            raise ValidationError("matching relationships must be symmetric one-to-one pairs")
        if manifest.workflow_assignment[case_id] == manifest.workflow_assignment[partner_id]:
            raise ValidationError("each matched pair must contain one case per workflow")
        pairs.add(tuple(sorted((case_id, partner_id))))
        left = manifest.matching_attributes[case_id]
        right = manifest.matching_attributes[partner_id]
        if left.get("expected_disposition") not in {"Accept", "Escalate"} or right.get("expected_disposition") not in {"Accept", "Escalate"}:
            raise ValidationError("protected matching metadata must carry an expected disposition for pair validation")
        if left.get("discrepancy_subtype") != right.get("discrepancy_subtype"):
            raise ValidationError("matched cases must share discrepancy subtype")
        if left.get("expected_disposition") != right.get("expected_disposition"):
            raise ValidationError("matched cases must share expected disposition")
        if not matching_attributes_match(left, right):
            raise ValidationError("matched cases do not satisfy the configured matching criteria")
    if len(pairs) != 12:
        raise ValidationError("evaluation manifest must contain exactly 12 matched pairs")

    for block_id, workflow_id in blocks.items():
        group = [case for case in manifest.case_ids if manifest.block_assignment[case] == block_id]
        if len(group) != 6:
            raise ValidationError("each ABBA block must contain exactly six cases")
        if any(manifest.workflow_assignment[case] != workflow_id for case in group):
            raise ValidationError("block workflow assignment is inconsistent with ABBA order")
        if sorted(manifest.presentation_order[case] for case in group) != [1, 2, 3, 4, 5, 6]:
            raise ValidationError("presentation order must be 1..6 within each block")
        block_counts = {category: sum(manifest.category[case] == category for case in group) for category in categories}
        if block_counts != {"routine": 2, "benign_discrepancy": 1, "material_discrepancy": 1, "exception": 2}:
            raise ValidationError("each ABBA block requires 2 routine, 1 benign, 1 material, and 2 exception cases")
        outcomes = [manifest.matching_attributes[case].get("expected_disposition") for case in group]
        if outcomes.count("Accept") != 3 or outcomes.count("Escalate") != 3:
            raise ValidationError("each ABBA block must contain three expected accepts and three expected escalations")
