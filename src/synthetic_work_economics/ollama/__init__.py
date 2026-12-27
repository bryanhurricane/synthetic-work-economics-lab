"""Local Ollama HTTP client and provider-neutral adapter."""

from .adapter import OllamaProvider
from .client import DEFAULT_OLLAMA_BASE_URL, OllamaClient, OllamaStreamTransport, OllamaTransport
from .manager import ManagedModel, installed_model_names, list_managed_models, parse_managed_model, validate_model_identifier
from .catalog import CatalogModel, MODEL_CATALOG_REVIEWED, MODEL_CATALOG_SOURCE, MODEL_CATALOG_VERSION, available_model_catalog
from .readiness import OllamaReadiness, check_ollama_readiness, detect_local_installation, endpoint_is_local
from .operations import OllamaOperationBusy, OllamaOperationCoordinator, normalize_endpoint, ollama_operations

__all__ = [
    "DEFAULT_OLLAMA_BASE_URL",
    "OllamaClient",
    "OllamaStreamTransport",
    "OllamaProvider",
    "OllamaTransport",
    "ManagedModel",
    "list_managed_models",
    "installed_model_names",
    "parse_managed_model",
    "validate_model_identifier",
    "OllamaReadiness",
    "check_ollama_readiness",
    "detect_local_installation",
    "endpoint_is_local",
    "OllamaOperationBusy",
    "OllamaOperationCoordinator",
    "normalize_endpoint",
    "ollama_operations",
    "CatalogModel",
    "MODEL_CATALOG_VERSION",
    "MODEL_CATALOG_SOURCE",
    "MODEL_CATALOG_REVIEWED",
    "available_model_catalog",
]
