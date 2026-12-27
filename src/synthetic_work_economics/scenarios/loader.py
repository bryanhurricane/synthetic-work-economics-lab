"""JSON scenario and model cost profile loader (zero external dependencies)."""

from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from ..models import (
    DEFAULT_EXCLUDED_CATEGORIES,
    ModelCostProfile,
    ModelIdentity,
    OutcomeRecord,
    ValidationError,
    WorkflowScenario,
)


def _load_json_dict(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    try:
        raw = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"Unable to read JSON file {file_path}: {exc}") from exc
    try:
        data = json.loads(raw, parse_float=Decimal)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in {file_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"Expected JSON object in {file_path}, got {type(data).__name__}")
    return data


def _require_fields(data: dict[str, Any], required: tuple[str, ...], context: str) -> None:
    missing = [key for key in required if key not in data]
    if missing:
        raise ValidationError(f"Missing required {context} fields: {', '.join(missing)}")


def _parse_outcome_record(data: dict[str, Any] | None) -> OutcomeRecord | None:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValidationError("outcome record must be a JSON object")
    return OutcomeRecord(
        generated=data.get("generated"),
        submitted=data.get("submitted"),
        reviewed=data.get("reviewed"),
        accepted=data.get("accepted", 0),
        rejected=data.get("rejected"),
        corrected=data.get("corrected", 0),
        reworked=data.get("reworked", 0),
        accepted_established=data.get("accepted_established", "accepted" in data),
        accepted_basis=data.get("accepted_basis", "assumed"),
    )


def parse_scenario(data: dict[str, Any]) -> WorkflowScenario:
    """Parse and validate a WorkflowScenario from a JSON-compatible dictionary."""
    required = (
        "scenario_id",
        "scenario_version",
        "description",
        "workload_volume",
        "input_tokens_per_item",
        "output_tokens_per_item",
        "hourly_labor_rate",
        "manual_processing_minutes",
        "agent_review_minutes",
        "exception_rate",
        "exception_handling_minutes",
    )
    _require_fields(data, required, "scenario")

    included = tuple(
        data.get(
            "included_categories",
            (
                "theoretical_token_cost",
                "human_processing_labor",
                "human_review_and_verification",
                "exception_handling",
                "correction_and_rework",
                "fixed_platform_allocation",
            ),
        )
    )
    excluded = tuple(data.get("excluded_categories", DEFAULT_EXCLUDED_CATEGORIES))

    return WorkflowScenario(
        scenario_id=str(data["scenario_id"]),
        scenario_version=str(data["scenario_version"]),
        description=str(data["description"]),
        currency=str(data.get("currency", "USD")),
        workload_volume=data["workload_volume"],
        input_tokens_per_item=data["input_tokens_per_item"],
        output_tokens_per_item=data["output_tokens_per_item"],
        hourly_labor_rate=data["hourly_labor_rate"],
        manual_processing_minutes=data["manual_processing_minutes"],
        agent_review_minutes=data["agent_review_minutes"],
        exception_rate=data["exception_rate"],
        exception_handling_minutes=data["exception_handling_minutes"],
        correction_rate=data.get("correction_rate", "0"),
        correction_minutes=data.get("correction_minutes", "0"),
        rework_rate=data.get("rework_rate", "0"),
        rework_minutes=data.get("rework_minutes", "0"),
        platform_allocation=data.get("platform_allocation", "0"),
        generation_expenditure=data.get("generation_expenditure"),
        exception_includes_correction=bool(data.get("exception_includes_correction", False)),
        manual_outcomes=_parse_outcome_record(data.get("manual_outcomes")),
        agent_outcomes=_parse_outcome_record(data.get("agent_outcomes")),
        included_categories=included,
        excluded_categories=excluded,
        notes=str(data.get("notes", "")),
    )


def load_scenario(path: str | Path) -> WorkflowScenario:
    """Load and validate a WorkflowScenario from a JSON file."""
    return parse_scenario(_load_json_dict(path))


def parse_cost_profile(data: dict[str, Any]) -> ModelCostProfile:
    """Parse and validate a ModelCostProfile from a JSON-compatible dictionary."""
    _require_fields(data, ("model_identity",), "cost_profile")
    ident_raw = data["model_identity"]
    if not isinstance(ident_raw, dict):
        raise ValidationError("model_identity must be a JSON object")
    _require_fields(ident_raw, ("provider", "model_name"), "model_identity")

    identity = ModelIdentity(
        provider=str(ident_raw["provider"]),
        model_name=str(ident_raw["model_name"]),
        model_tag=str(ident_raw.get("model_tag", "")),
        digest=str(ident_raw.get("digest", "")),
        parameter_size=str(ident_raw.get("parameter_size", "")),
        quantization=str(ident_raw.get("quantization", "")),
        discovered_at=str(ident_raw.get("discovered_at", "")),
    )
    return ModelCostProfile(
        model_identity=identity,
        currency=str(data.get("currency", "USD")),
        input_rate_per_million_tokens=data.get("input_rate_per_million_tokens"),
        output_rate_per_million_tokens=data.get("output_rate_per_million_tokens"),
        rate_source=str(data.get("rate_source", "unconfigured")),
        effective_date=str(data.get("effective_date", "")),
        profile_version=str(data.get("profile_version", "1.0")),
        notes=str(data.get("notes", "")),
    )


def load_cost_profile(path: str | Path) -> ModelCostProfile:
    """Load and validate a ModelCostProfile from a JSON file."""
    return parse_cost_profile(_load_json_dict(path))


def _default_scenario_roots(extra_dirs: Sequence[str | Path] = ()) -> list[Path]:
    roots: list[Path] = []
    env_dir = os.environ.get("SWE_SCENARIOS_DIR")
    if env_dir:
        roots.append(Path(env_dir).expanduser().resolve())
    repo_examples = Path(__file__).resolve().parents[3] / "examples"
    if repo_examples.is_dir():
        roots.append(repo_examples)
    for d in extra_dirs:
        p = Path(d).expanduser().resolve()
        if p.is_dir():
            roots.append(p)
    return roots


def discover_scenarios(
    extra_dirs: Sequence[str | Path] = (),
) -> list[tuple[Path, WorkflowScenario, str]]:
    """Discover valid scenario JSON files from configured roots."""
    seen_ids: dict[str, tuple[Path, WorkflowScenario, str]] = {}
    for root in _default_scenario_roots(extra_dirs):
        candidates = sorted(list(root.glob("*.json")) + list(root.glob("*/scenario.json")))
        for path in candidates:
            scenario = load_scenario(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if scenario.scenario_id not in seen_ids:
                seen_ids[scenario.scenario_id] = (path, scenario, digest)
    return [seen_ids[sid] for sid in sorted(seen_ids)]


def resolve_scenario(
    scenario_id_or_path: str,
    extra_dirs: Sequence[str | Path] = (),
) -> tuple[Path, WorkflowScenario, str]:
    """Resolve a scenario by ID or JSON file path and return (path, scenario, sha256)."""
    candidate = Path(scenario_id_or_path).expanduser()
    if candidate.is_file():
        resolved = candidate.resolve()
        return resolved, load_scenario(resolved), hashlib.sha256(resolved.read_bytes()).hexdigest()
    for path, scenario, digest in discover_scenarios(extra_dirs):
        if scenario.scenario_id == scenario_id_or_path:
            return path, scenario, digest
    raise ValidationError(f"Scenario not found: {scenario_id_or_path!r}")
