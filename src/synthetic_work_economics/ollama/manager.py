"""Read-only model metadata and validated local model-manager operations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable

from ..providers.base import ProviderError
from .client import OllamaClient

_MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)?(?::[A-Za-z0-9][A-Za-z0-9._-]*)?$")


@dataclass(frozen=True)
class ManagedModel:
    name: str
    digest: str | None
    size_bytes: int | None
    parameter_size: str | None
    parameter_count: str | None
    quantization: str | None
    family: str | None
    architecture: str | None
    context_length: int | None
    metadata_error: str | None = None

    @property
    def disk_size_gb(self) -> Decimal | None:
        return Decimal(self.size_bytes) / Decimal("1000000000") if self.size_bytes is not None else None


def validate_model_identifier(name: str) -> str:
    cleaned = name.strip()
    if not _MODEL_ID.fullmatch(cleaned):
        raise ValueError("Enter a valid Ollama model identifier such as namespace/model:tag.")
    return cleaned


def _optional_text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _optional_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value > 0:
        return value
    if isinstance(value, str) and value.isdigit() and int(value) > 0:
        return int(value)
    return None


def parse_managed_model(entry: dict[str, Any], detail: dict[str, Any] | None = None, metadata_error: str | None = None) -> ManagedModel:
    """Parse actual Ollama inventory fields; absent values stay unknown."""
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    detail = detail if isinstance(detail, dict) else {}
    model_info = detail.get("model_info") if isinstance(detail.get("model_info"), dict) else {}
    families = details.get("families")
    family = _optional_text(details.get("family"))
    if family is None and isinstance(families, list):
        family = ", ".join(item for item in families if isinstance(item, str)) or None
    architecture = _optional_text(model_info.get("general.architecture"))
    context_length = None
    if architecture:
        context_length = _optional_positive_int(model_info.get(f"{architecture}.context_length"))
    if context_length is None:
        context_length = next((_optional_positive_int(value) for key, value in model_info.items() if isinstance(key, str) and key.endswith(".context_length") and _optional_positive_int(value) is not None), None)
    size = entry.get("size")
    size_bytes = size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None
    return ManagedModel(
        name=str(entry.get("name") or entry.get("model") or "Unknown model"),
        digest=_optional_text(entry.get("digest")),
        size_bytes=size_bytes,
        parameter_size=_optional_text(details.get("parameter_size")),
        parameter_count=_optional_text(model_info.get("general.parameter_count")) or (str(model_info["general.parameter_count"]) if isinstance(model_info.get("general.parameter_count"), int) else None),
        quantization=_optional_text(details.get("quantization_level")),
        family=family,
        architecture=architecture,
        context_length=context_length,
        metadata_error=metadata_error,
    )


def list_managed_models(client: OllamaClient, *, detail_loader: Callable[[str], dict[str, Any]] | None = None) -> list[ManagedModel]:
    data = client.list_tags()
    entries = data.get("models")
    if not isinstance(entries, list):
        raise ProviderError("Ollama /api/tags response did not contain a models list")
    show = detail_loader or client.show_model
    models = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ProviderError("Ollama /api/tags model entry was not an object")
        name = entry.get("name") or entry.get("model")
        if not isinstance(name, str) or not name.strip():
            raise ProviderError("Ollama /api/tags model entry was missing a model identifier")
        try:
            detail = show(name)
            models.append(parse_managed_model(entry, detail))
        except Exception as exc:
            models.append(parse_managed_model(entry, metadata_error=str(exc)))
    return models


def installed_model_names(client: OllamaClient) -> set[str]:
    data = client.list_tags()
    entries = data.get("models")
    if not isinstance(entries, list):
        raise ProviderError("Ollama /api/tags response did not contain a models list")
    return {str(entry.get("name") or entry.get("model")) for entry in entries if isinstance(entry, dict) and (entry.get("name") or entry.get("model"))}
