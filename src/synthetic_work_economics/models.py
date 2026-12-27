"""Typed data models and validation for Synthetic Work Economics."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

VALID_RATE_SOURCES = frozenset({"user-defined", "preset", "imported", "unconfigured"})
DEFAULT_EXCLUDED_CATEGORIES = (
    "electricity_and_hardware_depreciation",
    "development_and_integration_amortization",
    "maintenance_and_monitoring",
    "regression_testing",
    "failure_exposure_and_downstream_consequences",
)


class ValidationError(ValueError):
    """Raised when scenario, cost profile, or outcome inputs are invalid."""


def to_decimal(value: Any, field_name: str) -> Decimal:
    """Convert an int, str, or Decimal to Decimal without float binary rounding."""
    if isinstance(value, bool):
        raise ValidationError(f"{field_name} must be a decimal number, not bool")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        try:
            result = Decimal(value.strip())
        except InvalidOperation as exc:
            raise ValidationError(f"{field_name} has invalid decimal value: {value!r}") from exc
    elif isinstance(value, float):
        result = Decimal(str(value))
    else:
        raise ValidationError(f"{field_name} must be numeric or numeric string, got {type(value).__name__}")
    if not result.is_finite():
        raise ValidationError(f"{field_name} must be finite")
    return result


def to_non_negative_decimal(value: Any, field_name: str) -> Decimal:
    """Parse a Decimal and require it to be >= 0."""
    result = to_decimal(value, field_name)
    if result < Decimal("0"):
        raise ValidationError(f"{field_name} must be >= 0, got {result}")
    return result


def to_rate_decimal(value: Any, field_name: str) -> Decimal:
    """Parse a fractional rate in [0, 1]."""
    result = to_non_negative_decimal(value, field_name)
    if result > Decimal("1"):
        raise ValidationError(f"{field_name} must be <= 1, got {result}")
    return result


def to_non_negative_int(value: Any, field_name: str) -> int:
    """Parse an integer and require it to be >= 0."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field_name} must be an integer, got {type(value).__name__}")
    if value < 0:
        raise ValidationError(f"{field_name} must be >= 0, got {value}")
    return value


@dataclass(frozen=True)
class ModelIdentity:
    """Provider-independent identity metadata for a model."""

    provider: str
    model_name: str
    model_tag: str = ""
    digest: str = ""
    parameter_size: str = ""
    quantization: str = ""
    discovered_at: str = ""

    def __post_init__(self) -> None:
        if not self.provider.strip():
            raise ValidationError("model_identity.provider must be non-empty")
        if not self.model_name.strip():
            raise ValidationError("model_identity.model_name must be non-empty")


@dataclass(frozen=True)
class ModelCostProfile:
    """Configured token-rate assumptions for a model; never fabricates missing rates."""

    model_identity: ModelIdentity
    currency: str = "USD"
    input_rate_per_million_tokens: Decimal | None = None
    output_rate_per_million_tokens: Decimal | None = None
    rate_source: str = "unconfigured"
    is_illustrative: bool = False
    effective_date: str = ""
    profile_version: str = "1.0"
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.currency.strip():
            raise ValidationError("currency must be non-empty")
        if self.rate_source not in VALID_RATE_SOURCES:
            raise ValidationError(
                f"rate_source must be one of {sorted(VALID_RATE_SOURCES)}, got {self.rate_source!r}"
            )
        if self.input_rate_per_million_tokens is not None:
            object.__setattr__(
                self,
                "input_rate_per_million_tokens",
                to_non_negative_decimal(
                    self.input_rate_per_million_tokens,
                    "input_rate_per_million_tokens",
                ),
            )
        if self.output_rate_per_million_tokens is not None:
            object.__setattr__(
                self,
                "output_rate_per_million_tokens",
                to_non_negative_decimal(
                    self.output_rate_per_million_tokens,
                    "output_rate_per_million_tokens",
                ),
            )

    @property
    def has_configured_rates(self) -> bool:
        return (
            self.input_rate_per_million_tokens is not None
            and self.output_rate_per_million_tokens is not None
        )


@dataclass(frozen=True)
class OutcomeRecord:
    """Explicit outcome accounting; generated output is never treated as accepted work."""

    generated: int | None = None
    submitted: int | None = None
    reviewed: int | None = None
    accepted: int = 0
    rejected: int | None = None
    corrected: int = 0
    reworked: int = 0
    accepted_established: bool = True
    accepted_basis: str = "assumed"

    def __post_init__(self) -> None:
        for name in ("accepted", "corrected", "reworked"):
            object.__setattr__(self, name, to_non_negative_int(getattr(self, name), name))
        for name in ("generated", "submitted", "reviewed", "rejected"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, to_non_negative_int(value, name))
        if not isinstance(self.accepted_established, bool):
            raise ValidationError("accepted_established must be a boolean")
        if self.accepted_basis not in {"assumed", "observed", "reference_scored"}:
            raise ValidationError("accepted_basis must be assumed, observed, or reference_scored")
        if not self.accepted_established and self.accepted_basis != "assumed":
            raise ValidationError("unestablished accepted outcomes cannot claim an observed or reference-scored basis")
        if not self.accepted_established and self.accepted > 0:
            raise ValidationError("accepted must be 0 when accepted_established is False")
        known_cohorts = [value for value in (self.generated, self.submitted, self.reviewed) if value is not None]
        if self.accepted_established:
            for stage, population in (("generated", self.generated), ("submitted", self.submitted), ("reviewed", self.reviewed)):
                if population is not None and self.accepted > population:
                    raise ValidationError(f"accepted outcomes ({self.accepted}) exceed {stage} population ({population})")
        if self.rejected is not None:
            for stage, population in (("generated", self.generated), ("submitted", self.submitted), ("reviewed", self.reviewed)):
                if population is not None and self.rejected > population:
                    raise ValidationError(f"rejected outcomes ({self.rejected}) exceed {stage} population ({population})")
            if self.accepted_established and self.accepted + self.rejected > min(known_cohorts, default=self.accepted + self.rejected):
                raise ValidationError("accepted and rejected outcomes exceed an established generated/submitted/reviewed cohort")


@dataclass(frozen=True)
class WorkflowScenario:
    """Versioned workflow assumptions for manual baseline and agent-assisted comparison."""

    scenario_id: str
    scenario_version: str
    description: str
    currency: str
    workload_volume: int
    input_tokens_per_item: int
    output_tokens_per_item: int
    hourly_labor_rate: Decimal
    manual_processing_minutes: Decimal
    agent_review_minutes: Decimal
    exception_rate: Decimal
    exception_handling_minutes: Decimal
    correction_rate: Decimal = Decimal("0")
    correction_minutes: Decimal = Decimal("0")
    rework_rate: Decimal = Decimal("0")
    rework_minutes: Decimal = Decimal("0")
    platform_allocation: Decimal = Decimal("0")
    generation_expenditure: Decimal | None = None
    exception_includes_correction: bool = False
    manual_outcomes: OutcomeRecord | None = None
    agent_outcomes: OutcomeRecord | None = None
    included_categories: tuple[str, ...] = (
        "theoretical_token_cost",
        "human_processing_labor",
        "human_review_and_verification",
        "exception_handling",
        "correction_and_rework",
        "fixed_platform_allocation",
    )
    excluded_categories: tuple[str, ...] = DEFAULT_EXCLUDED_CATEGORIES
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.scenario_id.strip():
            raise ValidationError("scenario_id must be non-empty")
        if not self.scenario_version.strip():
            raise ValidationError("scenario_version must be non-empty")
        if not self.currency.strip():
            raise ValidationError("currency must be non-empty")
        object.__setattr__(self, "workload_volume", to_non_negative_int(self.workload_volume, "workload_volume"))
        object.__setattr__(
            self, "input_tokens_per_item", to_non_negative_int(self.input_tokens_per_item, "input_tokens_per_item")
        )
        object.__setattr__(
            self, "output_tokens_per_item", to_non_negative_int(self.output_tokens_per_item, "output_tokens_per_item")
        )
        object.__setattr__(self, "hourly_labor_rate", to_non_negative_decimal(self.hourly_labor_rate, "hourly_labor_rate"))
        object.__setattr__(
            self,
            "manual_processing_minutes",
            to_non_negative_decimal(self.manual_processing_minutes, "manual_processing_minutes"),
        )
        object.__setattr__(
            self, "agent_review_minutes", to_non_negative_decimal(self.agent_review_minutes, "agent_review_minutes")
        )
        object.__setattr__(self, "exception_rate", to_rate_decimal(self.exception_rate, "exception_rate"))
        object.__setattr__(
            self,
            "exception_handling_minutes",
            to_non_negative_decimal(self.exception_handling_minutes, "exception_handling_minutes"),
        )
        object.__setattr__(self, "correction_rate", to_rate_decimal(self.correction_rate, "correction_rate"))
        object.__setattr__(
            self, "correction_minutes", to_non_negative_decimal(self.correction_minutes, "correction_minutes")
        )
        object.__setattr__(self, "rework_rate", to_rate_decimal(self.rework_rate, "rework_rate"))
        object.__setattr__(self, "rework_minutes", to_non_negative_decimal(self.rework_minutes, "rework_minutes"))
        object.__setattr__(
            self, "platform_allocation", to_non_negative_decimal(self.platform_allocation, "platform_allocation")
        )
        if self.generation_expenditure is not None:
            object.__setattr__(self, "generation_expenditure", to_non_negative_decimal(self.generation_expenditure, "generation_expenditure"))
        for label, outcomes in (("manual", self.manual_outcomes), ("agent", self.agent_outcomes)):
            if outcomes is None:
                continue
            for stage, count in (("generated", outcomes.generated), ("submitted", outcomes.submitted), ("reviewed", outcomes.reviewed), ("accepted", outcomes.accepted if outcomes.accepted_established else None), ("rejected", outcomes.rejected)):
                if count is not None and count > self.workload_volume:
                    raise ValidationError(f"{label} {stage} outcomes ({count}) exceed workload volume ({self.workload_volume})")
        if self.exception_includes_correction and (
            self.correction_rate > Decimal("0") and self.correction_minutes > Decimal("0")
        ):
            raise ValidationError(
                "Double-counting guard: exception_includes_correction is True, "
                "so separate correction_rate/correction_minutes must not also be > 0"
            )


@dataclass(frozen=True)
class CostDriver:
    """Explicit difference/driver entry explaining a cost delta between workflows."""

    code: str
    description: str
    manual_amount: Decimal
    agent_amount: Decimal
    delta_amount: Decimal


@dataclass(frozen=True)
class HumanCostBreakdown:
    """Component-level human labor cost breakdown."""

    manual_processing: Decimal = Decimal("0")
    review: Decimal = Decimal("0")
    exception_handling: Decimal = Decimal("0")
    correction: Decimal = Decimal("0")
    rework: Decimal = Decimal("0")

    @property
    def total(self) -> Decimal:
        return (
            self.manual_processing
            + self.review
            + self.exception_handling
            + self.correction
            + self.rework
        )


@dataclass(frozen=True)
class ComparisonResult:
    """Deterministic comparison of manual baseline vs. agent-assisted workflow."""

    run_id: str
    created_at: str
    calculation_version: str
    scenario_id: str
    scenario_version: str
    currency: str
    model_identity: ModelIdentity | None
    model_cost_profile_version: str | None
    total_input_tokens: int
    total_output_tokens: int
    theoretical_input_cost: Decimal | None
    theoretical_output_cost: Decimal | None
    theoretical_token_cost: Decimal | None
    measured_inference: dict[str, Any] | None
    manual_human_costs: HumanCostBreakdown
    agent_human_costs: HumanCostBreakdown
    human_workflow_cost_manual: Decimal
    human_workflow_cost_agent: Decimal
    platform_allocation: Decimal
    manual_total_cost: Decimal
    agent_non_token_cost: Decimal
    agent_modeled_total_cost: Decimal | None
    absolute_cost_difference: Decimal | None
    percentage_difference: Decimal | None
    manual_outcomes: OutcomeRecord
    agent_outcomes: OutcomeRecord
    manual_cost_per_accepted_outcome: Decimal | None
    agent_cost_per_accepted_outcome: Decimal | None
    cost_drivers: tuple[CostDriver, ...] = field(default_factory=tuple)
    included_categories: tuple[str, ...] = field(default_factory=tuple)
    excluded_categories: tuple[str, ...] = field(default_factory=tuple)
    assumptions: tuple[str, ...] = field(default_factory=tuple)
    limitations: tuple[str, ...] = field(default_factory=tuple)
    unavailable_measurements: tuple[str, ...] = field(default_factory=tuple)
    generation_expenditure: Decimal | None = None
    cost_shifting_warnings: tuple[str, ...] = field(default_factory=tuple)
    independently_verified_accepted_count: int | None = None
    cost_per_independently_verified_accepted: Decimal | None = None
