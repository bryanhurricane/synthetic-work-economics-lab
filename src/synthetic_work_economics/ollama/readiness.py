"""Non-invasive Ollama installation and service readiness detection."""

from __future__ import annotations

import ipaddress
import os
import platform
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from ..providers.base import ProviderError
from .client import DEFAULT_OLLAMA_BASE_URL, OllamaClient


@dataclass(frozen=True)
class OllamaReadiness:
    endpoint: str
    endpoint_is_local: bool
    status: str
    version: str | None = None
    model_count: int | None = None
    local_install_detected: bool | None = None
    install_source: str | None = None
    detail: str | None = None

    @property
    def connected(self) -> bool:
        return self.status in {"available", "available_no_models", "inventory_unavailable"}


def endpoint_is_local(endpoint: str) -> bool:
    try:
        host = (urlsplit(endpoint).hostname or "").lower()
    except ValueError:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def detect_local_installation(*, system: str | None = None, environ: dict[str, str] | None = None) -> tuple[bool, str | None]:
    """Detect a local CLI or desktop installation without starting it."""
    system = system or platform.system()
    environ = environ if environ is not None else dict(os.environ)
    executable = shutil.which("ollama")
    if executable:
        return True, f"CLI at {executable}"
    candidates: list[Path] = []
    if system == "Darwin":
        candidates = [Path("/Applications/Ollama.app"), Path.home() / "Applications" / "Ollama.app"]
    elif system == "Windows":
        local_app_data = environ.get("LOCALAPPDATA")
        program_files = environ.get("ProgramFiles", r"C:\Program Files")
        if local_app_data:
            candidates.append(Path(local_app_data) / "Programs" / "Ollama" / "ollama app.exe")
        candidates.append(Path(program_files) / "Ollama" / "ollama app.exe")
    return (True, f"Application at {candidate}") if (candidate := next((path for path in candidates if path.exists()), None)) else (False, None)


def check_ollama_readiness(
    endpoint: str = DEFAULT_OLLAMA_BASE_URL,
    *,
    client: OllamaClient | None = None,
    installation_detector=detect_local_installation,
) -> OllamaReadiness:
    """Classify local installation and endpoint reachability independently."""
    local = endpoint_is_local(endpoint)
    installed, install_source = installation_detector() if local else (None, None)
    client = client or OllamaClient(base_url=endpoint, timeout_seconds=3.0)
    try:
        version = client.runtime_version()
    except (ProviderError, OSError, ValueError) as exc:
        if not local:
            return OllamaReadiness(endpoint, False, "remote_unreachable", detail=str(exc))
        status = "local_installed_service_unavailable" if installed else "local_not_detected"
        return OllamaReadiness(endpoint, True, status, local_install_detected=installed, install_source=install_source, detail=str(exc))
    try:
        inventory = client.list_tags()
        models = inventory.get("models")
        if not isinstance(models, list):
            raise ProviderError("Ollama /api/tags response did not contain a models list")
    except (ProviderError, OSError, ValueError) as exc:
        return OllamaReadiness(endpoint, local, "inventory_unavailable", version=version, local_install_detected=installed, install_source=install_source, detail=str(exc))
    status = "available" if models else "available_no_models"
    return OllamaReadiness(endpoint, local, status, version=version, model_count=len(models), local_install_detected=installed, install_source=install_source)
