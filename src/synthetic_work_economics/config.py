"""Local JSON configuration and model/rate persistence."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from .models import (
    ModelCostProfile,
    ModelIdentity,
    ValidationError,
    to_non_negative_decimal,
)

DEFAULT_CONFIG_DIR_NAME = ".synthetic-work-economics"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
FORBIDDEN_CREDENTIAL_KEYS = frozenset(
    {"api_key", "apikey", "token", "access_token", "secret", "password", "private_key"}
)


def resolve_config_dir(config_dir: str | Path | None = None) -> Path:
    """Resolve configuration directory from explicit flag, SWE_HOME, or user home."""
    if config_dir is not None:
        return Path(config_dir).expanduser().resolve()
    env_home = os.environ.get("SWE_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / DEFAULT_CONFIG_DIR_NAME).resolve()


def _check_no_credentials(data: Any, path: str = "") -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in FORBIDDEN_CREDENTIAL_KEYS and value not in (None, ""):
                raise ValidationError(
                    f"Refusing to store credential field {key!r} in plaintext config"
                )
            _check_no_credentials(value, f"{path}.{key}" if path else str(key))
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            _check_no_credentials(item, f"{path}[{idx}]")


def _read_json_dict(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"Unable to read {path}: {exc}") from exc
    try:
        data = json.loads(raw, parse_float=Decimal)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"Expected JSON object in {path}")
    _check_no_credentials(data)
    return data


def _write_json_dict(path: Path, data: dict[str, Any]) -> None:
    _check_no_credentials(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


@dataclass
class LocalConfig:
    """Validated local JSON configuration (never stores API keys)."""

    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    default_currency: str = "USD"
    scenario_dirs: list[str] = field(default_factory=list)
    cost_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LocalConfig":
        base_url = str(data.get("ollama_base_url", DEFAULT_OLLAMA_BASE_URL)).strip()
        if not base_url:
            raise ValidationError("ollama_base_url must be non-empty")
        currency = str(data.get("default_currency", "USD")).strip()
        if not currency:
            raise ValidationError("default_currency must be non-empty")
        raw_dirs = data.get("scenario_dirs", [])
        if not isinstance(raw_dirs, list) or not all(isinstance(d, str) for d in raw_dirs):
            raise ValidationError("scenario_dirs must be a list of path strings")
        raw_profiles = data.get("cost_profiles", {})
        if not isinstance(raw_profiles, dict):
            raise ValidationError("cost_profiles must be a JSON object")
        return cls(
            ollama_base_url=base_url,
            default_currency=currency,
            scenario_dirs=list(raw_dirs),
            cost_profiles=dict(raw_profiles),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "ollama_base_url": self.ollama_base_url,
            "default_currency": self.default_currency,
            "scenario_dirs": list(self.scenario_dirs),
            "cost_profiles": dict(self.cost_profiles),
        }


class ConfigStore:
    """Manages local JSON configuration and discovered model metadata separately."""

    def __init__(self, config_dir: str | Path | None = None) -> None:
        self.root = resolve_config_dir(config_dir)
        self.config_path = self.root / "config.json"
        self.models_path = self.root / "models.json"
        self.runs_dir = self.root / "runs"
        self.comparisons_dir = self.root / "comparisons"

    @staticmethod
    def model_key(provider: str, model_id: str) -> str:
        return f"{provider.strip()}:{model_id.strip()}"

    def ensure_initialized(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.comparisons_dir.mkdir(parents=True, exist_ok=True)
        if not self.config_path.exists():
            _write_json_dict(self.config_path, LocalConfig().to_dict())
        if not self.models_path.exists():
            _write_json_dict(self.models_path, {"models": {}})

    def load_config(self) -> LocalConfig:
        if not self.config_path.exists():
            return LocalConfig()
        return LocalConfig.from_dict(_read_json_dict(self.config_path))

    def save_config(self, config: LocalConfig) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        _write_json_dict(self.config_path, config.to_dict())

    def load_discovered_models(self) -> dict[str, ModelIdentity]:
        if not self.models_path.exists():
            return {}
        data = _read_json_dict(self.models_path)
        raw_models = data.get("models", {})
        if not isinstance(raw_models, dict):
            raise ValidationError("models.json 'models' must be an object")
        result: dict[str, ModelIdentity] = {}
        for key, item in raw_models.items():
            if not isinstance(item, dict):
                raise ValidationError(f"models.json entry {key!r} must be an object")
            result[key] = ModelIdentity(
                provider=str(item["provider"]),
                model_name=str(item["model_name"]),
                model_tag=str(item.get("model_tag", "")),
                digest=str(item.get("digest", "")),
                parameter_size=str(item.get("parameter_size", "")),
                quantization=str(item.get("quantization", "")),
                discovered_at=str(item.get("discovered_at", "")),
            )
        return result

    def save_discovered_models(self, identities: list[ModelIdentity]) -> int:
        self.ensure_initialized()
        existing = self.load_discovered_models()
        for ident in identities:
            key = self.model_key(ident.provider, ident.model_name)
            existing[key] = ident
        serialized = {
            key: {
                "provider": ident.provider,
                "model_name": ident.model_name,
                "model_tag": ident.model_tag,
                "digest": ident.digest,
                "parameter_size": ident.parameter_size,
                "quantization": ident.quantization,
                "discovered_at": ident.discovered_at,
            }
            for key, ident in sorted(existing.items())
        }
        _write_json_dict(self.models_path, {"models": serialized})
        return len(identities)

    def get_cost_profile(self, provider: str, model_id: str) -> ModelCostProfile | None:
        config = self.load_config()
        key = self.model_key(provider, model_id)
        raw = config.cost_profiles.get(key)
        if raw is None:
            return None
        discovered = self.load_discovered_models().get(key)
        identity = discovered or ModelIdentity(provider=provider, model_name=model_id)
        return ModelCostProfile(
            model_identity=identity,
            currency=str(raw.get("currency", config.default_currency)),
            input_rate_per_million_tokens=raw.get("input_rate_per_million_tokens"),
            output_rate_per_million_tokens=raw.get("output_rate_per_million_tokens"),
            rate_source=str(raw.get("rate_source", "user-defined")),
            effective_date=str(raw.get("effective_date", "")),
            profile_version=str(raw.get("profile_version", "1.0")),
            notes=str(raw.get("notes", "")),
        )

    def set_rate(
        self,
        *,
        provider: str,
        model_id: str,
        input_rate: str | Decimal,
        output_rate: str | Decimal,
        currency: str | None = None,
        rate_source: str = "user-defined",
        notes: str = "",
    ) -> ModelCostProfile:
        self.ensure_initialized()
        config = self.load_config()
        resolved_currency = (currency or config.default_currency).strip()
        in_dec = to_non_negative_decimal(input_rate, "input_rate")
        out_dec = to_non_negative_decimal(output_rate, "output_rate")

        discovered = self.load_discovered_models().get(self.model_key(provider, model_id))
        identity = discovered or ModelIdentity(provider=provider, model_name=model_id)
        profile = ModelCostProfile(
            model_identity=identity,
            currency=resolved_currency,
            input_rate_per_million_tokens=in_dec,
            output_rate_per_million_tokens=out_dec,
            rate_source=rate_source,
            effective_date=date.today().isoformat(),
            profile_version="1.0",
            notes=notes,
        )
        config.cost_profiles[self.model_key(provider, model_id)] = {
            "currency": profile.currency,
            "input_rate_per_million_tokens": str(in_dec),
            "output_rate_per_million_tokens": str(out_dec),
            "rate_source": profile.rate_source,
            "effective_date": profile.effective_date,
            "profile_version": profile.profile_version,
            "notes": profile.notes,
        }
        self.save_config(config)
        return profile
