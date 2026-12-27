"""Offline, versioned discovery catalog of commonly used Ollama library tags.

The catalog is an aid to discovery, not a live availability or suitability
claim. Installed state always comes from the configured Ollama service.
"""

from __future__ import annotations

from dataclasses import dataclass


MODEL_CATALOG_VERSION = "2026.12.26.1"
MODEL_CATALOG_SOURCE = "https://ollama.com/library"
MODEL_CATALOG_REVIEWED = "2026-12-26"


@dataclass(frozen=True)
class CatalogModel:
    identifier: str
    display_name: str
    category: str
    family: str
    parameter_size: str | None
    parameter_count: str | None
    quantization: str | None
    estimated_download_gb: str | None
    context_length: int | None


# Sizes and tag metadata are the official library's listed default-tag values
# at the catalog review date. Ollama may revise tags, sizes, and availability.
_CATALOG = (
    CatalogModel("gemma3:1b", "Gemma 3 · 1B", "Lightweight", "gemma3", "1B", "1.0B", "Q4_0", "0.81", 32768),
    CatalogModel("qwen2.5:3b", "Qwen 2.5 · 3B", "Lightweight", "qwen2.5", "3B", "3.09B", "Q4_K_M", "1.9", 32768),
    CatalogModel("gemma3:4b", "Gemma 3 · 4B", "General purpose", "gemma3", "4B", "4.3B", "Q4_K_M", "3.4", 131072),
    CatalogModel("qwen2.5:7b", "Qwen 2.5 · 7B", "General purpose", "qwen2.5", "7B", "7.62B", "Q4_K_M", "4.7", 32768),
    CatalogModel("llama3.1:8b", "Llama 3.1 · 8B", "General purpose", "llama3.1", "8B", "8.03B", "Q4_K_M", "4.9", 131072),
    CatalogModel("mistral:7b", "Mistral · 7B", "General purpose", "mistral", "7B", "7.25B", "Q4_K_M", "4.4", 32768),
    CatalogModel("gemma3:12b", "Gemma 3 · 12B", "Higher parameter count", "gemma3", "12B", None, "Q4_K_M", "8.2", 131072),
    CatalogModel("qwen2.5:14b", "Qwen 2.5 · 14B", "Higher parameter count", "qwen2.5", "14B", "14.8B", "Q4_K_M", "9.0", 32768),
    CatalogModel("deepseek-r1:7b", "DeepSeek R1 · 7B", "Reasoning oriented", "deepseek-r1", "7B", "7.62B", "Q4_K_M", "4.7", 131072),
    CatalogModel("deepseek-r1:14b", "DeepSeek R1 · 14B", "Reasoning oriented", "deepseek-r1", "14B", "14.8B", "Q4_K_M", "9.0", 131072),
    CatalogModel("phi4:14b", "Phi 4 · 14B", "Higher parameter count", "phi4", "14B", "14.7B", "Q4_K_M", "9.1", 16384),
)


def available_model_catalog() -> tuple[CatalogModel, ...]:
    """Return the bundled catalog without making a network request."""
    return _CATALOG
