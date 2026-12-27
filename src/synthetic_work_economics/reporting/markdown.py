"""Deterministic Markdown report generation from persisted records."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from ..economics.costs import quantize_currency
from ..storage import build_run_comparison_record


def _fmt_money(value: Any, currency: str) -> str:
    if value is None:
        return "unavailable"
    return f"{quantize_currency(Decimal(str(value)))} {currency}"


def _fmt_pct(value: Any) -> str:
    if value is None:
        return "unavailable"
    return f"{quantize_currency(Decimal(str(value)), '0.1')}%"


def _fmt_opt(value: Any, suffix: str = "") -> str:
    if value is None:
        return "unavailable"
    return f"{value}{suffix}"


def _render_pricing(summary: dict[str, Any]) -> str:
    cp = summary.get("cost_profile")
    currency = summary["currency"]
    if not cp or cp.get("input_rate_per_million_tokens") is None:
        return "unavailable (not configured)"
    in_r = cp["input_rate_per_million_tokens"]
    out_r = cp["output_rate_per_million_tokens"]
    src = cp.get("rate_source", "user-defined")
    return f"{in_r} in / {out_r} out per 1M tokens ({currency}, {src})"


def _render_run_section(summary: dict[str, Any]) -> list[str]:
    currency = summary["currency"]
    outcomes = summary["agent_outcomes"]
    lines = [
        f"### Run `{summary['run_id']}` — `{summary['provider_id']}:{summary['model_name']}`",
        "",
        f"- **Scenario:** `{summary['scenario_id']}` v{summary['scenario_version']} (`sha256:{summary['scenario_sha256'][:12]}`)",
        f"- **Description:** {summary['scenario_description']}",
        f"- **Model digest/version:** `{summary.get('model_version_or_digest') or 'unavailable'}`",
        f"- **Execution status:** `{summary['execution_status']}`",
    ]
    if summary.get("error_type") or summary.get("error_message"):
        lines.append(
            f"- **Execution error:** `{summary.get('error_type')}` — {summary.get('error_message')}"
        )
    lines.extend(
        [
            f"- **Measured tokens:** input={_fmt_opt(summary.get('measured_input_tokens'))} ({summary.get('input_token_source')}), "
            f"output={_fmt_opt(summary.get('measured_output_tokens'))} ({summary.get('output_token_source')})",
            f"- **Inference timing (ms):** total={_fmt_opt(summary.get('total_duration_ms'))}, "
            f"prompt_eval={_fmt_opt(summary.get('prompt_eval_duration_ms'))}, "
            f"generation={_fmt_opt(summary.get('generation_duration_ms'))}, "
            f"load={_fmt_opt(summary.get('load_duration_ms'))}",
            f"- **Token price assumptions:** {_render_pricing(summary)}",
            f"- **Theoretical token cost:** {_fmt_money(summary.get('theoretical_token_cost'), currency)}",
            f"- **Selected generation expenditure:** {_fmt_money(summary.get('generation_expenditure'), currency)}",
            f"- **Measured token cost:** {_fmt_money(summary.get('measured_token_cost'), currency)}",
            f"- **Human workflow cost (agent-assisted):** {_fmt_money(summary['human_workflow_cost_agent'], currency)}",
            f"- **Platform allocation:** {_fmt_money(summary['platform_allocation'], currency)}",
            f"- **Agent non-token subtotal:** {_fmt_money(summary['agent_non_token_cost'], currency)}",
            f"- **Agent modeled total cost:** {_fmt_money(summary.get('agent_modeled_total_cost'), currency)}",
            f"- **Manual baseline total cost:** {_fmt_money(summary['manual_total_cost'], currency)}",
            f"- **Savings / additional cost (manual - agent):** {_fmt_money(summary.get('absolute_cost_difference'), currency)} "
            f"({_fmt_pct(summary.get('percentage_difference'))})",
            f"- **Outcomes:** generated={outcomes['generated']}, submitted={outcomes['submitted']}, "
            f"reviewed={outcomes['reviewed']}, accepted={outcomes['accepted']}, rejected={outcomes['rejected']}, "
            f"corrected={outcomes['corrected']}, reworked={outcomes['reworked']}",
            f"- **Cost per accepted outcome:** manual={_fmt_money(summary.get('manual_cost_per_accepted_outcome'), currency)}, "
            f"agent={_fmt_money(summary.get('agent_cost_per_accepted_outcome'), currency)}",
            f"- **Acceptance evidence basis:** `{summary.get('accepted_basis', 'assumed')}`; independent verification cost: {_fmt_money(summary.get('cost_per_independently_verified_accepted'), currency)}",
            *[f"- **Cost-shifting warning:** {item}" for item in summary.get("cost_shifting_warnings", [])],
            "",
        ]
    )
    return lines


def render_run_markdown(run_record: dict[str, Any]) -> str:
    """Render a deterministic Markdown report for a single persisted run."""
    summary = build_run_comparison_record(
        [run_record, run_record],
        comparison_id=f"single-{run_record['run_id']}",
        created_at_utc=run_record["created_at_utc"],
    )["runs"][0]
    lines = [
        f"# Synthetic Work Economics — Run Report (`{summary['run_id']}`)",
        "",
        f"Generated from persisted run record (`{run_record['created_at_utc']}`). No model re-execution performed.",
        "",
        *_render_run_section(summary),
        "## Assumptions",
        *[f"- {item}" for item in summary.get("assumptions", [])],
        "",
        "## Included and Excluded Categories",
        f"- **Included:** {', '.join(summary.get('included_categories', []))}",
        f"- **Excluded:** {', '.join(summary.get('excluded_categories', []))}",
        "",
        "## Unavailable Measurements",
        *[f"- {item}" for item in summary.get("unavailable_measurements", [])],
        "",
        "## Limitations",
        *[f"- {item}" for item in summary.get("limitations", [])],
        "",
    ]
    return "\n".join(lines)


def render_comparison_markdown(comparison_record: dict[str, Any]) -> str:
    """Render a deterministic Markdown report for a persisted multi-run comparison."""
    lines = [
        f"# Synthetic Work Economics — Comparison Report (`{comparison_record['comparison_id']}`)",
        "",
        f"- **Created (UTC):** {comparison_record['created_at_utc']}",
        f"- **Run IDs:** {', '.join(f'`{rid}`' for rid in comparison_record['run_ids'])}",
        f"- **Scenarios:** {', '.join(f'`{sid}`' for sid in comparison_record['scenario_ids'])}",
        "",
        "## Side-by-Side Summary",
        "",
        "| Run ID | Provider:Model | Status | Input/Output Tokens | Duration (ms) | Non-Token Subtotal | Modeled Total | Savings (Manual - Agent) | Accepted | Cost / Accepted |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in comparison_record["runs"]:
        cur = s["currency"]
        toks = f"{_fmt_opt(s.get('measured_input_tokens'))} / {_fmt_opt(s.get('measured_output_tokens'))}"
        sav = (
            f"{_fmt_money(s.get('absolute_cost_difference'), cur)} ({_fmt_pct(s.get('percentage_difference'))})"
            if s.get("absolute_cost_difference") is not None
            else "unavailable"
        )
        lines.append(
            f"| `{s['run_id']}` | `{s['provider_id']}:{s['model_name']}` | `{s['execution_status']}` | "
            f"{toks} | {_fmt_opt(s.get('total_duration_ms'))} | "
            f"{_fmt_money(s['agent_non_token_cost'], cur)} | {_fmt_money(s.get('agent_modeled_total_cost'), cur)} | "
            f"{sav} | {s['agent_outcomes']['accepted']} | "
            f"{_fmt_money(s.get('agent_cost_per_accepted_outcome'), cur)} |"
        )
    lines.append("")
    for s in comparison_record["runs"]:
        lines.extend(_render_run_section(s))

    lines.append("## Comparison Limitations")
    for lim in comparison_record.get("comparison_limitations", []):
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)
