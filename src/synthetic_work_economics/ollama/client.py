"""Read-only discovery and opt-in execution HTTP client for local Ollama."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable, Iterable

from ..providers.base import ProviderError, ProviderTimeoutError


def _connection_error(url: str, exc: BaseException) -> ProviderError:
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    error_type = ProviderTimeoutError if isinstance(reason, TimeoutError) else ProviderError
    return error_type(f"Connection to Ollama at {url} failed: {exc}")

DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"

OllamaTransport = Callable[[str, str, dict[str, Any] | None, float], tuple[int, str]]
OllamaStreamTransport = Callable[[str, str, dict[str, Any] | None, float], tuple[int, Iterable[str]]]


def _default_transport(
    method: str,
    url: str,
    payload: dict[str, Any] | None,
    timeout: float,
) -> tuple[int, str]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return int(exc.code), err_body
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _connection_error(url, exc) from exc


def _default_stream_transport(
    method: str,
    url: str,
    payload: dict[str, Any] | None,
    timeout: float,
) -> tuple[int, Iterable[str]]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/x-ndjson, application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        response = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return int(exc.code), (raw,)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise _connection_error(url, exc) from exc

    def lines():
        try:
            for line in response:
                yield line.decode("utf-8", errors="replace")
        finally:
            response.close()

    return int(response.status), lines()


class OllamaClient:
    """Thin, injectable HTTP client for Ollama's local REST API."""

    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        *,
        timeout_seconds: float = 30.0,
        transport: OllamaTransport | None = None,
        stream_transport: OllamaStreamTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._transport = transport or _default_transport
        self._stream_transport = stream_transport or _default_stream_transport

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            status, raw = self._transport(method, url, payload, self.timeout_seconds)
        except TimeoutError as exc:
            raise ProviderTimeoutError(f"Client request to Ollama at {url} timed out: {exc}") from exc
        if status >= 400:
            raise ProviderError(f"Ollama HTTP {status} for {path}: {raw[:300]}")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"Malformed JSON response from Ollama {path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ProviderError(f"Expected JSON object from Ollama {path}, got {type(parsed).__name__}")
        return parsed

    def list_tags(self) -> dict[str, Any]:
        """Call GET /api/tags (read-only model discovery)."""
        return self._request_json("GET", "/api/tags")

    def runtime_version(self) -> str:
        """Return Ollama's self-reported runtime version."""
        data = self._request_json("GET", "/api/version")
        version = data.get("version")
        if not isinstance(version, str) or not version.strip():
            raise ProviderError("Malformed /api/version response: missing version")
        return version.strip()

    def show_model(self, model_name: str) -> dict[str, Any]:
        """Call POST /api/show (read-only model metadata)."""
        return self._request_json("POST", "/api/show", {"name": model_name})

    def pull_model(self, model_name: str, progress_callback: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """Pull an explicitly selected local model and forward NDJSON progress events."""
        status, lines = self._stream_transport(
            "POST", f"{self.base_url}/api/pull", {"model": model_name, "stream": True}, self.timeout_seconds
        )
        if status >= 400:
            body = "\n".join(lines)
            raise ProviderError(f"Ollama HTTP {status} for /api/pull: {body[:300]}")
        last: dict[str, Any] | None = None
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"Malformed NDJSON response from Ollama /api/pull: {exc}") from exc
            if not isinstance(event, dict):
                raise ProviderError("Ollama /api/pull emitted a non-object progress event")
            if event.get("error"):
                raise ProviderError(f"Ollama model download failed: {event['error']}")
            last = event
            if progress_callback is not None:
                progress_callback(event)
        if last is None or last.get("status") != "success":
            raise ProviderError("Ollama model download ended without a success status")
        return last

    def delete_model(self, model_name: str) -> None:
        """Delete one explicitly selected local model through Ollama's API."""
        status, raw = self._transport("DELETE", f"{self.base_url}/api/delete", {"model": model_name}, self.timeout_seconds)
        if status >= 400:
            raise ProviderError(f"Ollama HTTP {status} for /api/delete: {raw[:300]}")
        if raw.strip():
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"Malformed JSON response from Ollama /api/delete: {exc}") from exc
            if isinstance(parsed, dict) and parsed.get("error"):
                raise ProviderError(f"Ollama model deletion failed: {parsed['error']}")

    def generate(
        self,
        model_name: str,
        prompt: str,
        *,
        system_prompt: str | None = None,
        options: dict[str, Any] | None = None,
        format: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call POST /api/generate with stream=False."""
        payload: dict[str, Any] = {
            "model": model_name,
            "prompt": prompt,
            "stream": False,
        }
        if system_prompt is not None:
            payload["system"] = system_prompt
        if options:
            payload["options"] = options
        if format is not None:
            payload["format"] = format
        return self._request_json("POST", "/api/generate", payload)

    def chat(
        self,
        model_name: str,
        prompt: str,
        *,
        system_prompt: str | None = None,
        options: dict[str, Any] | None = None,
        format: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call POST /api/chat with stream=False."""
        messages: list[dict[str, str]] = []
        if system_prompt is not None:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "stream": False,
        }
        if options:
            payload["options"] = options
        if format is not None:
            payload["format"] = format
        return self._request_json("POST", "/api/chat", payload)

    def probe_tokenize(self, model_name: str, text: str) -> tuple[bool, list[int] | None, str | None]:
        """Feature-detect POST /api/tokenize without custom tokenization fallback."""
        url = f"{self.base_url}/api/tokenize"
        try:
            status, raw = self._transport(
                "POST",
                url,
                {"model": model_name, "prompt": text},
                self.timeout_seconds,
            )
        except ProviderError as exc:
            return False, None, str(exc)

        if status in (404, 405, 501):
            return False, None, f"native tokenization endpoint not supported (HTTP {status})"
        if status >= 400:
            return False, None, f"Ollama HTTP {status} from /api/tokenize: {raw[:200]}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            return False, None, f"Malformed JSON from /api/tokenize: {exc}"
        if not isinstance(parsed, dict) or not isinstance(parsed.get("tokens"), list):
            return False, None, "Ollama /api/tokenize response did not include a tokens list"
        return True, parsed["tokens"], None
