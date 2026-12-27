"""Process-local exclusion between model management and inference requests."""

from __future__ import annotations

from contextlib import contextmanager
from threading import Condition
from typing import Iterator
from urllib.parse import urlsplit, urlunsplit
import ipaddress


def normalize_endpoint(endpoint: str) -> str:
    """Canonicalize equivalent Ollama endpoints for process-local exclusion."""
    candidate = endpoint.strip().rstrip("/")
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower().rstrip(".")
        scheme = parts.scheme.lower()
        port = parts.port
    except ValueError:
        return candidate
    if not host or not scheme:
        return candidate
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if local:
        host = "loopback"
    default_port = 80 if scheme == "http" else 443 if scheme == "https" else None
    netloc = host if port is None or port == default_port else f"{host}:{port}"
    path = parts.path.rstrip("/")
    return urlunsplit((scheme, netloc, path, parts.query, ""))


class OllamaOperationBusy(RuntimeError):
    """Raised when an inventory mutation overlaps a request to the endpoint."""


class OllamaOperationCoordinator:
    def __init__(self) -> None:
        self._condition = Condition()
        self._inference_count: dict[str, int] = {}
        self._management_active: set[str] = set()

    @contextmanager
    def inference(self, endpoint: str) -> Iterator[None]:
        key = normalize_endpoint(endpoint)
        with self._condition:
            if key in self._management_active:
                raise OllamaOperationBusy("Ollama model management is active for this endpoint; try the inference request again shortly.")
            self._inference_count[key] = self._inference_count.get(key, 0) + 1
        try:
            yield
        finally:
            with self._condition:
                remaining = self._inference_count.get(key, 1) - 1
                if remaining:
                    self._inference_count[key] = remaining
                else:
                    self._inference_count.pop(key, None)
                self._condition.notify_all()

    @contextmanager
    def management(self, endpoint: str) -> Iterator[None]:
        key = normalize_endpoint(endpoint)
        with self._condition:
            if key in self._management_active or self._inference_count.get(key, 0):
                raise OllamaOperationBusy("Model management is unavailable while an inference request is active or another model operation is running.")
            self._management_active.add(key)
        try:
            yield
        finally:
            with self._condition:
                self._management_active.discard(key)
                self._condition.notify_all()

    def busy(self, endpoint: str) -> bool:
        key = normalize_endpoint(endpoint)
        with self._condition:
            return key in self._management_active or bool(self._inference_count.get(key, 0))


ollama_operations = OllamaOperationCoordinator()
