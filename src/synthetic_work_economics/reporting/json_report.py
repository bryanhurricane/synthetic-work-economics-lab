"""Deterministic JSON report generation from persisted run or comparison records."""

from __future__ import annotations

import json
from typing import Any

from ..storage import build_run_comparison_record


def render_run_json(run_record: dict[str, Any]) -> str:
    """Render a single persisted run as a reproducible JSON report (omitting prompt/response)."""
    single_summary = build_run_comparison_record(
        [run_record, run_record],
        comparison_id=f"single-{run_record['run_id']}",
        created_at_utc=run_record["created_at_utc"],
    )["runs"][0]
    payload = {
        "report_type": "run_report",
        "schema_version": 1,
        "run": single_summary,
        "reproducible_from_persisted_record": True,
    }
    return json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"


def render_comparison_json(comparison_record: dict[str, Any]) -> str:
    """Render a persisted comparison record as a deterministic JSON report."""
    payload = {
        "report_type": "comparison_report",
        "schema_version": 1,
        "comparison_id": comparison_record["comparison_id"],
        "created_at_utc": comparison_record["created_at_utc"],
        "run_ids": comparison_record["run_ids"],
        "scenario_ids": comparison_record["scenario_ids"],
        "runs": comparison_record["runs"],
        "comparison_limitations": comparison_record.get("comparison_limitations", []),
        "reproducible_from_persisted_record": True,
    }
    return json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"
