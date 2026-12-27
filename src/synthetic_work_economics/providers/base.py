"""Provider-neutral execution contract and normalized inference records."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping, Protocol, runtime_checkable

from ..models import ModelIdentity

VALID_EXECUTION_STATUSES = frozenset({"completed", "error", "interrupted", "unavailable"})
VALID_TOKEN_SOURCES = frozenset({"provider_native", "unavailable"})


class ProviderError(RuntimeError):
    """Raised on provider communication, selection, or protocol errors."""


class ProviderTimeoutError(ProviderError):
    """Raised when the client-side provider request deadline is reached."""


@dataclass(frozen=True)
class ProviderCapabilities:
    """Feature-detected capabilities of a model provider instance."""

    provider_id: str
    supports_discovery: bool = True
    supports_generation: bool = True
    supports_chat: bool = True
    supports_native_tokenization: bool = False
    tokenization_endpoint: str | None = None
    notes: str = ""


@dataclass(frozen=True)
class TokenEstimate:
    """Preflight token count from provider-native tokenization (never custom-approximated)."""

    provider_id: str
    model_name: str
    token_count: int | None
    source: str = "unavailable"
    available: bool = False
    reason: str | None = None


@dataclass(frozen=True)
class ExecutionRequest:
    """Provider-neutral inference execution request."""

    workload_id: str
    run_id: str
    model_name: str
    prompt: str
    system_prompt: str | None = None
    mode: str = "generate"
    temperature: float | None = None
    max_tokens: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # Appended after metadata to preserve the established positional API.
    context_window: int | None = None
    seed: int | None = None

    def __post_init__(self) -> None:
        if self.context_window is not None and (type(self.context_window) is not int or self.context_window <= 0):
            raise ValueError("context_window must be a positive integer or None")
        if self.seed is not None and type(self.seed) is not int:
            raise ValueError("seed must be an integer or None")


@dataclass(frozen=True)
class ExecutionRecord:
    """Provider-neutral normalized execution and measurement record.

    Optional measurements remain None when not exposed by a provider;
    missing measurements are never fabricated.
    """

    provider_id: str
    provider_model_id: str
    model_display_name: str
    model_version_or_digest: str | None
    input_tokens: int | None
    output_tokens: int | None
    input_token_source: str
    output_token_source: str
    prompt_eval_duration_ms: Decimal | None
    generation_duration_ms: Decimal | None
    total_duration_ms: Decimal | None
    load_duration_ms: Decimal | None
    status: str
    timestamp_utc: str
    workload_id: str
    run_id: str
    response_text: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    client_elapsed_ms: Decimal | None = None
    model_parameter_size: str | None = None
    model_quantization: str | None = None
    runtime_configuration: Mapping[str, Any] | None = None
    pricing_profile_id: str | None = None
    pricing_input_rate_per_million: Decimal | None = None
    pricing_output_rate_per_million: Decimal | None = None
    pricing_is_illustrative: bool = False
    pricing_rate_source: str | None = None
    pricing_rate_unit: str | None = None
    pricing_currency: str | None = None
    termination_reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in VALID_EXECUTION_STATUSES:
            raise ValueError(f"Invalid execution status: {self.status!r}")
        if self.input_token_source not in VALID_TOKEN_SOURCES:
            raise ValueError(f"Invalid input_token_source: {self.input_token_source!r}")
        if self.output_token_source not in VALID_TOKEN_SOURCES:
            raise ValueError(f"Invalid output_token_source: {self.output_token_source!r}")
        if self.client_elapsed_ms is not None and (self.client_elapsed_ms < 0):
            raise ValueError("client_elapsed_ms must be non-negative")


@runtime_checkable
class ModelProvider(Protocol):
    """Small, typed provider interface for discovery, selection, and execution."""

    @property
    def provider_id(self) -> str:
        """Stable identifier for the provider adapter (e.g., 'ollama')."""
        ...

    def list_models(self) -> list[ModelIdentity]:
        """Discover locally available or configured models (read-only)."""
        ...

    def select_model(self, model_name: str) -> ModelIdentity:
        """Verify and return the selected model's identity."""
        ...

    def detect_capabilities(self) -> ProviderCapabilities:
        """Probe provider capabilities without modifying installed models."""
        ...

    def estimate_tokens(self, model_name: str, text: str) -> TokenEstimate:
        """Attempt provider-native preflight tokenization; never approximate."""
        ...

    def execute(self, request: ExecutionRequest) -> ExecutionRecord:
        """Submit an execution request and return a normalized ExecutionRecord."""
        ...
