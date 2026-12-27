"""Local JSON persistence for execution runs and comparisons."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import ConfigStore
from .models import (
    ComparisonResult,
    ModelCostProfile,
    ValidationError,
    WorkflowScenario,
)
from .providers.base import ExecutionRecord, ExecutionRequest


def _to_json_ready(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _to_json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_ready(v) for v in value]
    if hasattr(value, "__dataclass_fields__"):
        return {
            field_name: _to_json_ready(getattr(value, field_name))
            for field_name in value.__dataclass_fields__
        }
    return value


def serialize_run_record(
    *,
    run_id: str,
    created_at_utc: str,
    scenario: WorkflowScenario,
    scenario_sha256: str,
    request: ExecutionRequest,
    execution_record: ExecutionRecord,
    cost_profile: ModelCostProfile | None,
    comparison: ComparisonResult,
) -> dict[str, Any]:
    """Build a complete, inspectable JSON-serializable run record."""
    return {
        "schema_version": 1,
        "run_id": run_id,
        "created_at_utc": created_at_utc,
        "scenario": {
            "scenario_id": scenario.scenario_id,
            "scenario_version": scenario.scenario_version,
            "scenario_sha256": scenario_sha256,
            "description": scenario.description,
            "currency": scenario.currency,
            "workload_volume": scenario.workload_volume,
            "hourly_labor_rate": str(scenario.hourly_labor_rate),
            "manual_processing_minutes": str(scenario.manual_processing_minutes),
            "agent_review_minutes": str(scenario.agent_review_minutes),
            "exception_rate": str(scenario.exception_rate),
            "exception_handling_minutes": str(scenario.exception_handling_minutes),
            "correction_rate": str(scenario.correction_rate),
            "correction_minutes": str(scenario.correction_minutes),
            "rework_rate": str(scenario.rework_rate),
            "rework_minutes": str(scenario.rework_minutes),
            "platform_allocation": str(scenario.platform_allocation),
            "generation_expenditure": str(scenario.generation_expenditure) if scenario.generation_expenditure is not None else None,
            "exception_includes_correction": scenario.exception_includes_correction,
        },
        "provider_id": execution_record.provider_id,
        "model_identity": {
            "provider": execution_record.provider_id,
            "model_name": execution_record.model_display_name,
            "provider_model_id": execution_record.provider_model_id,
            "model_version_or_digest": execution_record.model_version_or_digest,
        },
        "execution_request": {
            "workload_id": request.workload_id,
            "run_id": request.run_id,
            "model_name": request.model_name,
            "mode": request.mode,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
            "prompt": request.prompt,
            "system_prompt": request.system_prompt,
        },
        "execution_record": _to_json_ready(execution_record),
        "cost_profile": _to_json_ready(cost_profile) if cost_profile is not None else None,
        "economics": _to_json_ready(comparison),
    }


def build_run_comparison_record(
    runs: list[dict[str, Any]],
    *,
    comparison_id: str | None = None,
    created_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build a persisted comparison record across two or more completed runs."""
    if len(runs) < 2:
        raise ValidationError("Comparing runs requires at least two run IDs")

    comp_id = comparison_id or f"cmp-{uuid.uuid4().hex[:12]}"
    timestamp = created_at_utc or datetime.now(timezone.utc).isoformat()

    summaries: list[dict[str, Any]] = []
    scenario_ids: set[str] = set()
    for run in runs:
        sc = run["scenario"]
        ec = run["economics"]
        ex = run["execution_record"]
        cp = run.get("cost_profile")
        scenario_ids.add(sc["scenario_id"])
        agent_outcomes = ec["agent_outcomes"]
        accepted = agent_outcomes["accepted"]
        generated = agent_outcomes["generated"]
        acceptance_rate = (
            str((Decimal(accepted) / Decimal(generated)) * Decimal("100"))
            if agent_outcomes.get("accepted_established") and generated is not None and generated > 0
            else None
        )
        summaries.append(
            {
                "run_id": run["run_id"],
                "scenario_id": sc["scenario_id"],
                "scenario_version": sc["scenario_version"],
                "scenario_sha256": sc["scenario_sha256"],
                "scenario_description": sc["description"],
                "currency": sc["currency"],
                "provider_id": run["provider_id"],
                "model_name": run["model_identity"]["model_name"],
                "model_version_or_digest": run["model_identity"].get("model_version_or_digest"),
                "execution_status": ex["status"],
                "error_type": ex.get("error_type"),
                "error_message": ex.get("error_message"),
                "measured_input_tokens": ex.get("input_tokens"),
                "measured_output_tokens": ex.get("output_tokens"),
                "input_token_source": ex.get("input_token_source"),
                "output_token_source": ex.get("output_token_source"),
                "total_duration_ms": ex.get("total_duration_ms"),
                "prompt_eval_duration_ms": ex.get("prompt_eval_duration_ms"),
                "generation_duration_ms": ex.get("generation_duration_ms"),
                "load_duration_ms": ex.get("load_duration_ms"),
                "cost_profile": cp,
                "theoretical_token_cost": ec.get("theoretical_token_cost"),
                "measured_token_cost": (ec.get("measured_inference") or {}).get("measured_token_cost"),
                "human_workflow_cost_manual": ec["human_workflow_cost_manual"],
                "human_workflow_cost_agent": ec["human_workflow_cost_agent"],
                "platform_allocation": ec["platform_allocation"],
                "generation_expenditure": ec.get("generation_expenditure"),
                "agent_non_token_cost": ec["agent_non_token_cost"],
                "agent_modeled_total_cost": ec.get("agent_modeled_total_cost"),
                "manual_total_cost": ec["manual_total_cost"],
                "absolute_cost_difference": ec.get("absolute_cost_difference"),
                "percentage_difference": ec.get("percentage_difference"),
                "agent_outcomes": agent_outcomes,
                "acceptance_rate_percent": acceptance_rate,
                "manual_cost_per_accepted_outcome": ec.get("manual_cost_per_accepted_outcome"),
                "agent_cost_per_accepted_outcome": ec.get("agent_cost_per_accepted_outcome"),
                "accepted_basis": agent_outcomes.get("accepted_basis", "assumed"),
                "independently_verified_accepted_count": ec.get("independently_verified_accepted_count"),
                "cost_per_independently_verified_accepted": ec.get("cost_per_independently_verified_accepted"),
                "cost_shifting_warnings": ec.get("cost_shifting_warnings", []),
                "exception_rate": sc["exception_rate"],
                "correction_rate": sc["correction_rate"],
                "included_categories": ec.get("included_categories", []),
                "excluded_categories": ec.get("excluded_categories", []),
                "assumptions": ec.get("assumptions", []),
                "limitations": ec.get("limitations", []),
                "unavailable_measurements": ec.get("unavailable_measurements", []),
            }
        )

    return {
        "schema_version": 1,
        "comparison_id": comp_id,
        "created_at_utc": timestamp,
        "run_ids": [r["run_id"] for r in runs],
        "scenario_ids": sorted(scenario_ids),
        "runs": summaries,
        "comparison_limitations": [
            "Using the same scenario does not establish that different models or runs produced equivalent accepted work.",
            "Measured inference performance and configured token price assumptions are kept separate.",
            "Non-token subtotals are never represented as complete modeled totals when token pricing is unavailable.",
        ],
    }


class RunStore:
    """Persists and retrieves immutable JSON run and comparison records."""

    def __init__(self, config_store: ConfigStore) -> None:
        self.config_store = config_store

    def save_run(self, record: dict[str, Any]) -> Path:
        self.config_store.ensure_initialized()
        run_id = record["run_id"]
        path = self.config_store.runs_dir / f"{run_id}.json"
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite existing run record: {path}")
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def load_run(self, run_id: str) -> dict[str, Any]:
        path = self.config_store.runs_dir / f"{run_id}.json"
        if not path.exists():
            raise ValidationError(f"Run not found: {run_id!r}")
        return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)

    def list_runs(self) -> list[dict[str, Any]]:
        if not self.config_store.runs_dir.exists():
            return []
        records: list[dict[str, Any]] = []
        for path in sorted(self.config_store.runs_dir.glob("*.json")):
            records.append(json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal))
        records.sort(key=lambda r: r.get("created_at_utc", ""), reverse=True)
        return records

    def save_comparison(self, record: dict[str, Any]) -> Path:
        self.config_store.ensure_initialized()
        comp_id = record["comparison_id"]
        path = self.config_store.comparisons_dir / f"{comp_id}.json"
        if path.exists():
            raise FileExistsError(f"Refusing to overwrite existing comparison: {path}")
        path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def load_comparison(self, comparison_id: str) -> dict[str, Any]:
        path = self.config_store.comparisons_dir / f"{comparison_id}.json"
        if not path.exists():
            raise ValidationError(f"Comparison not found: {comparison_id!r}")
        return json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
