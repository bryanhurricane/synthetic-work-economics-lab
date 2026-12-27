"""Ollama adapter implementing the provider-neutral ModelProvider contract."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import time
from typing import Any

from ..models import ModelIdentity
from ..providers.base import (
    ExecutionRecord,
    ExecutionRequest,
    ProviderCapabilities,
    ProviderError,
    ProviderTimeoutError,
    TokenEstimate,
)
from .client import DEFAULT_OLLAMA_BASE_URL, OllamaClient

NS_PER_MS = Decimal("1000000")


def _ns_to_ms(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return Decimal(value) / NS_PER_MS


def _opt_non_neg_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _split_model_tag(full_name: str) -> tuple[str, str]:
    if ":" in full_name:
        name, tag = full_name.split(":", 1)
        return name, tag
    return full_name, ""


class OllamaProvider:
    """Provider-neutral adapter for a local Ollama service."""

    def __init__(
        self,
        client: OllamaClient | None = None,
        *,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
    ) -> None:
        self._client = client or OllamaClient(base_url=base_url)

    @property
    def provider_id(self) -> str:
        return "ollama"

    def list_models(self) -> list[ModelIdentity]:
        """Discover locally installed Ollama models without modifying inventory."""
        data = self._client.list_tags()
        raw_models = data.get("models")
        if not isinstance(raw_models, list):
            raise ProviderError("Malformed /api/tags response: 'models' must be a list")

        discovered_at = datetime.now(timezone.utc).isoformat()
        identities: list[ModelIdentity] = []
        for entry in raw_models:
            if not isinstance(entry, dict):
                raise ProviderError("Malformed /api/tags response: model entry must be an object")
            raw_name = entry.get("name") or entry.get("model")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ProviderError("Malformed /api/tags response: model entry missing 'name'")
            base_name, tag = _split_model_tag(raw_name.strip())
            details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
            identities.append(
                ModelIdentity(
                    provider=self.provider_id,
                    model_name=raw_name.strip(),
                    model_tag=tag or str(details.get("family", "")),
                    digest=str(entry.get("digest", "")),
                    parameter_size=str(details.get("parameter_size", "")),
                    quantization=str(details.get("quantization_level", "")),
                    discovered_at=discovered_at,
                )
            )
            _ = base_name
        return identities

    def select_model(self, model_name: str) -> ModelIdentity:
        """Verify an installed Ollama model exists and return its identity."""
        installed = self.list_models()
        for identity in installed:
            if identity.model_name == model_name:
                return identity
        raise ProviderError(f"Ollama model {model_name!r} is not installed locally")

    def runtime_version(self) -> str:
        return self._client.runtime_version()

    def detect_capabilities(self, probe_model: str | None = None) -> ProviderCapabilities:
        """Feature-detect installed Ollama capabilities including native tokenization."""
        target_model = probe_model
        if target_model is None:
            models = self.list_models()
            if models:
                target_model = models[0].model_name

        supports_tokenize = False
        notes = "No installed model available to probe /api/tokenize"
        if target_model is not None:
            supported, _, reason = self._client.probe_tokenize(target_model, "probe")
            supports_tokenize = supported
            notes = (
                "Native /api/tokenize endpoint detected"
                if supported
                else (reason or "Native tokenization endpoint unavailable")
            )

        return ProviderCapabilities(
            provider_id=self.provider_id,
            supports_discovery=True,
            supports_generation=True,
            supports_chat=True,
            supports_native_tokenization=supports_tokenize,
            tokenization_endpoint="/api/tokenize" if supports_tokenize else None,
            notes=notes,
        )

    def estimate_tokens(self, model_name: str, text: str) -> TokenEstimate:
        """Use Ollama's native tokenization endpoint when supported; never approximate."""
        supported, tokens, reason = self._client.probe_tokenize(model_name, text)
        if not supported or tokens is None:
            return TokenEstimate(
                provider_id=self.provider_id,
                model_name=model_name,
                token_count=None,
                source="unavailable",
                available=False,
                reason=reason or "native tokenization unavailable",
            )
        return TokenEstimate(
            provider_id=self.provider_id,
            model_name=model_name,
            token_count=len(tokens),
            source="provider_native",
            available=True,
            reason=None,
        )

    def execute(self, request: ExecutionRequest) -> ExecutionRecord:
        """Execute a generation or chat request and normalize measurements."""
        timestamp = datetime.now(timezone.utc).isoformat()
        options: dict[str, Any] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        if request.context_window is not None:
            options["num_ctx"] = request.context_window
        if request.seed is not None:
            options["seed"] = request.seed
        structured_format = request.metadata.get("format")
        started = time.monotonic()
        client_elapsed = lambda: (Decimal(str((time.monotonic() - started) * 1000)).quantize(Decimal("0.001")))
        parameter_size = request.metadata.get("parameter_size")
        quantization = request.metadata.get("quantization")
        runtime_configuration = request.metadata.get("runtime_configuration")
        discovered_digest = request.metadata.get("model_digest")

        try:
            if request.mode == "chat":
                raw = self._client.chat(
                    request.model_name,
                    request.prompt,
                    system_prompt=request.system_prompt,
                    options=options or None,
                    format=structured_format,
                )
            elif request.mode == "generate":
                raw = self._client.generate(
                    request.model_name,
                    request.prompt,
                    system_prompt=request.system_prompt,
                    options=options or None,
                    format=structured_format,
                )
            else:
                raise ProviderError(f"Unsupported execution mode: {request.mode!r}")
        except ProviderError as exc:
            message = str(exc)
            is_missing = "HTTP 404" in message
            return ExecutionRecord(
                provider_id=self.provider_id,
                provider_model_id=request.model_name,
                model_display_name=request.model_name,
                model_version_or_digest=str(discovered_digest) if discovered_digest else None,
                input_tokens=None,
                output_tokens=None,
                input_token_source="unavailable",
                output_token_source="unavailable",
                prompt_eval_duration_ms=None,
                generation_duration_ms=None,
                total_duration_ms=None,
                load_duration_ms=None,
                status="unavailable" if is_missing else "error",
                timestamp_utc=timestamp,
                workload_id=request.workload_id,
                run_id=request.run_id,
                response_text=None,
                error_type="ModelUnavailable" if is_missing else "ClientTimeout" if isinstance(exc, ProviderTimeoutError) else "ProviderError",
                error_message=message,
                client_elapsed_ms=client_elapsed(), model_parameter_size=str(parameter_size) if parameter_size else None,
                model_quantization=str(quantization) if quantization else None, runtime_configuration=runtime_configuration,
            )

        input_tokens = _opt_non_neg_int(raw.get("prompt_eval_count"))
        output_tokens = _opt_non_neg_int(raw.get("eval_count"))
        done = raw.get("done")
        status = "completed" if done is True else "interrupted"

        if request.mode == "chat":
            msg = raw.get("message")
            response_text = msg.get("content") if isinstance(msg, dict) and isinstance(msg.get("content"), str) else None
        else:
            response_text = raw.get("response") if isinstance(raw.get("response"), str) else None

        digest_raw = raw.get("digest") or discovered_digest
        digest = str(digest_raw) if isinstance(digest_raw, str) and digest_raw.strip() else None

        return ExecutionRecord(
            provider_id=self.provider_id,
            provider_model_id=str(raw.get("model") or request.model_name),
            model_display_name=request.model_name,
            model_version_or_digest=digest,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            input_token_source="provider_native" if input_tokens is not None else "unavailable",
            output_token_source="provider_native" if output_tokens is not None else "unavailable",
            prompt_eval_duration_ms=_ns_to_ms(raw.get("prompt_eval_duration")),
            generation_duration_ms=_ns_to_ms(raw.get("eval_duration")),
            total_duration_ms=_ns_to_ms(raw.get("total_duration")),
            load_duration_ms=_ns_to_ms(raw.get("load_duration")),
            status=status,
            timestamp_utc=timestamp,
            workload_id=request.workload_id,
            run_id=request.run_id,
            response_text=response_text,
            error_type="InterruptedExecution" if status == "interrupted" else None,
            error_message="Ollama response did not mark done=true" if status == "interrupted" else None,
            client_elapsed_ms=client_elapsed(), model_parameter_size=str(parameter_size) if parameter_size else None,
            model_quantization=str(quantization) if quantization else None, runtime_configuration=runtime_configuration,
            termination_reason=raw.get("done_reason") if isinstance(raw.get("done_reason"), str) else None,
        )
