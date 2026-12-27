"""Installable CLI entry point (`swe`) for Synthetic Work Economics."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from .config import ConfigStore, LocalConfig
from .economics.compare import compare_workflows
from .economics.costs import quantize_currency
from .models import ValidationError
from .ollama import OllamaProvider
from .providers.base import ExecutionRequest, ModelProvider, ProviderError
from .reporting import (
    render_comparison_json,
    render_comparison_markdown,
    render_run_json,
    render_run_markdown,
)
from .scenarios import discover_scenarios, resolve_scenario
from .storage import RunStore, build_run_comparison_record, serialize_run_record

ProviderFactory = Callable[[str, LocalConfig], ModelProvider]


def _default_provider_factory(provider_id: str, config: LocalConfig) -> ModelProvider:
    if provider_id == "ollama":
        return OllamaProvider(base_url=config.ollama_base_url)
    raise ProviderError(
        f"Unsupported provider {provider_id!r}. Available providers in this release: ollama"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="swe",
        description="Synthetic Work Economics — local-first workflow economics and Ollama comparison CLI.",
    )
    parser.add_argument(
        "--config-dir",
        default=None,
        help="Alternate configuration and run-storage directory (defaults to SWE_HOME or ~/.synthetic-work-economics).",
    )
    sub = parser.add_subparsers(dest="group", required=True)

    # swe models ...
    models_p = sub.add_parser("models", help="Discover and inspect locally available models")
    models_sub = models_p.add_subparsers(dest="models_cmd", required=True)
    m_disc = models_sub.add_parser("discover", help="Discover models from a provider (read-only)")
    m_disc.add_argument("--provider", default="ollama")
    m_list = models_sub.add_parser("list", help="List locally discovered models and rate status")
    m_list.add_argument("--provider", default=None)
    m_show = models_sub.add_parser("show", help="Show metadata and configured rates for a model")
    m_show.add_argument("model_id")
    m_show.add_argument("--provider", default="ollama")

    # swe scenario ...
    scen_p = sub.add_parser("scenario", help="List and inspect workflow scenarios")
    scen_sub = scen_p.add_subparsers(dest="scenario_cmd", required=True)
    scen_sub.add_parser("list", help="List available JSON scenarios")
    s_show = scen_sub.add_parser("show", help="Show details of a scenario")
    s_show.add_argument("scenario_id")

    # swe config ...
    cfg_p = sub.add_parser("config", help="Inspect configuration and set model token rates")
    cfg_sub = cfg_p.add_subparsers(dest="config_cmd", required=True)
    cfg_sub.add_parser("show", help="Show current local configuration")
    c_rate = cfg_sub.add_parser("set-rate", help="Set per-million-token rates for a model")
    c_rate.add_argument("model_id")
    c_rate.add_argument("--provider", default="ollama")
    c_rate.add_argument("--input", required=True, dest="input_rate", help="Input rate per 1M tokens")
    c_rate.add_argument("--output", required=True, dest="output_rate", help="Output rate per 1M tokens")
    c_rate.add_argument("--currency", default=None)
    c_rate.add_argument("--source", default="user-defined", choices=("user-defined", "preset", "imported"))
    c_rate.add_argument("--notes", default="")

    # swe run ...
    run_p = sub.add_parser("run", help="Execute a scenario against a model and persist the run record")
    run_p.add_argument("scenario_id")
    run_p.add_argument("--provider", default="ollama")
    run_p.add_argument("--model", required=True, dest="model_id")
    run_p.add_argument("--mode", default="generate", choices=("generate", "chat"))
    run_p.add_argument("--prompt", default=None, help="Optional explicit prompt override")

    # swe runs ...
    runs_p = sub.add_parser("runs", help="List and inspect persisted execution runs")
    runs_sub = runs_p.add_subparsers(dest="runs_cmd", required=True)
    runs_sub.add_parser("list", help="List persisted runs")
    r_show = runs_sub.add_parser("show", help="Show a persisted run record")
    r_show.add_argument("run_id")
    r_show.add_argument(
        "--include-content",
        action="store_true",
        help="Include prompt and response text in output (omitted by default for privacy)",
    )

    # swe compare ...
    cmp_p = sub.add_parser("compare", help="Compare two or more persisted runs")
    cmp_p.add_argument("run_ids", nargs="+", help="Two or more run IDs to compare")

    # swe report ...
    rep_p = sub.add_parser("report", help="Generate a reproducible Markdown or JSON report")
    rep_p.add_argument("target_id", help="Comparison ID (cmp-...) or Run ID (run-...)")
    rep_p.add_argument("--format", required=True, choices=("markdown", "json"))
    rep_p.add_argument("--output", default=None, help="Optional file path to write the report")

    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    provider_factory: ProviderFactory | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    factory = provider_factory or _default_provider_factory
    store = ConfigStore(args.config_dir)
    run_store = RunStore(store)

    try:
        if args.group == "models":
            return _handle_models(args, store, factory)
        if args.group == "scenario":
            return _handle_scenario(args, store)
        if args.group == "config":
            return _handle_config(args, store)
        if args.group == "run":
            return _handle_run(args, store, run_store, factory)
        if args.group == "runs":
            return _handle_runs(args, run_store)
        if args.group == "compare":
            return _handle_compare(args, run_store)
        if args.group == "report":
            return _handle_report(args, run_store)
    except (ValidationError, ProviderError, FileExistsError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 2


def _handle_models(args: argparse.Namespace, store: ConfigStore, factory: ProviderFactory) -> int:
    config = store.load_config()
    if args.models_cmd == "discover":
        provider = factory(args.provider, config)
        identities = provider.list_models()
        store.save_discovered_models(identities)
        print(f"Discovered {len(identities)} model(s) from provider '{args.provider}':")
        for ident in identities:
            profile = store.get_cost_profile(ident.provider, ident.model_name)
            rate_status = "configured" if (profile and profile.has_configured_rates) else "unconfigured"
            print(f"  - {ident.provider}:{ident.model_name} (digest={ident.digest or 'n/a'}, rates={rate_status})")
        return 0

    if args.models_cmd == "list":
        models = store.load_discovered_models()
        filtered = [
            (k, v) for k, v in sorted(models.items()) if args.provider is None or v.provider == args.provider
        ]
        if not filtered:
            print("No discovered models stored. Run `swe models discover` first.")
            return 0
        for _, ident in filtered:
            profile = store.get_cost_profile(ident.provider, ident.model_name)
            rate_status = (
                f"{profile.input_rate_per_million_tokens}/{profile.output_rate_per_million_tokens} {profile.currency}"
                if (profile and profile.has_configured_rates)
                else "unconfigured"
            )
            print(f"{ident.provider}:{ident.model_name}\t{ident.parameter_size or '-'}\t{rate_status}")
        return 0

    if args.models_cmd == "show":
        key = store.model_key(args.provider, args.model_id)
        ident = store.load_discovered_models().get(key)
        profile = store.get_cost_profile(args.provider, args.model_id)
        if ident is None and profile is None:
            print(f"Error: Model not found in local registry: {key}", file=sys.stderr)
            return 1
        out = {
            "identity": {
                "provider": (ident or profile.model_identity).provider,
                "model_name": (ident or profile.model_identity).model_name,
                "model_tag": (ident or profile.model_identity).model_tag,
                "digest": (ident or profile.model_identity).digest,
                "parameter_size": (ident or profile.model_identity).parameter_size,
                "quantization": (ident or profile.model_identity).quantization,
                "discovered_at": (ident or profile.model_identity).discovered_at,
            },
            "cost_profile": (
                {
                    "currency": profile.currency,
                    "input_rate_per_million_tokens": str(profile.input_rate_per_million_tokens),
                    "output_rate_per_million_tokens": str(profile.output_rate_per_million_tokens),
                    "rate_source": profile.rate_source,
                    "effective_date": profile.effective_date,
                    "notes": profile.notes,
                }
                if profile is not None
                else None
            ),
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0
    return 2


def _handle_scenario(args: argparse.Namespace, store: ConfigStore) -> int:
    config = store.load_config()
    if args.scenario_cmd == "list":
        scenarios = discover_scenarios(config.scenario_dirs)
        if not scenarios:
            print("No scenarios found.")
            return 0
        for path, sc, _ in scenarios:
            print(f"{sc.scenario_id}\tv{sc.scenario_version}\t{sc.workload_volume} items\t{path}")
        return 0

    if args.scenario_cmd == "show":
        path, sc, sha = resolve_scenario(args.scenario_id, config.scenario_dirs)
        print(
            json.dumps(
                {
                    "scenario_id": sc.scenario_id,
                    "scenario_version": sc.scenario_version,
                    "scenario_sha256": sha,
                    "path": str(path),
                    "description": sc.description,
                    "currency": sc.currency,
                    "workload_volume": sc.workload_volume,
                    "hourly_labor_rate": str(sc.hourly_labor_rate),
                    "manual_processing_minutes": str(sc.manual_processing_minutes),
                    "agent_review_minutes": str(sc.agent_review_minutes),
                    "exception_rate": str(sc.exception_rate),
                    "exception_handling_minutes": str(sc.exception_handling_minutes),
                    "platform_allocation": str(sc.platform_allocation),
                    "generation_expenditure": str(sc.generation_expenditure) if sc.generation_expenditure is not None else None,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    return 2


def _handle_config(args: argparse.Namespace, store: ConfigStore) -> int:
    if args.config_cmd == "show":
        config = store.load_config()
        print(
            json.dumps(
                {
                    "config_dir": str(store.root),
                    "config_path": str(store.config_path),
                    **config.to_dict(),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.config_cmd == "set-rate":
        profile = store.set_rate(
            provider=args.provider,
            model_id=args.model_id,
            input_rate=args.input_rate,
            output_rate=args.output_rate,
            currency=args.currency,
            rate_source=args.source,
            notes=args.notes,
        )
        print(
            f"Saved rate profile for {profile.model_identity.provider}:{profile.model_identity.model_name}: "
            f"input={profile.input_rate_per_million_tokens}/1M, "
            f"output={profile.output_rate_per_million_tokens}/1M {profile.currency} ({profile.rate_source})"
        )
        return 0
    return 2


def _handle_run(
    args: argparse.Namespace,
    store: ConfigStore,
    run_store: RunStore,
    factory: ProviderFactory,
) -> int:
    config = store.load_config()
    _, scenario, scenario_sha = resolve_scenario(args.scenario_id, config.scenario_dirs)
    provider = factory(args.provider, config)

    # Verify model exists on provider (or record unavailable execution if missing).
    try:
        ident = provider.select_model(args.model_id)
        store.save_discovered_models([ident])
    except ProviderError:
        ident = None

    run_id = f"run-{uuid.uuid4().hex[:12]}"
    created_at = datetime.now(timezone.utc).isoformat()
    prompt = args.prompt or (
        f"Evaluate synthetic workload scenario '{scenario.scenario_id}' "
        f"(v{scenario.scenario_version}): {scenario.description}"
    )
    request = ExecutionRequest(
        workload_id=scenario.scenario_id,
        run_id=run_id,
        model_name=args.model_id,
        prompt=prompt,
        mode=args.mode,
    )
    exec_rec = provider.execute(request)
    if ident is not None and not exec_rec.model_version_or_digest and ident.digest:
        exec_rec = type(exec_rec)(
            **{
                **{f: getattr(exec_rec, f) for f in exec_rec.__dataclass_fields__},
                "model_version_or_digest": ident.digest,
            }
        )

    cost_profile = store.get_cost_profile(args.provider, args.model_id)
    comparison = compare_workflows(
        scenario,
        cost_profile,
        execution_records=[exec_rec],
        run_id=run_id,
        created_at=created_at,
    )
    persisted = serialize_run_record(
        run_id=run_id,
        created_at_utc=created_at,
        scenario=scenario,
        scenario_sha256=scenario_sha,
        request=request,
        execution_record=exec_rec,
        cost_profile=cost_profile,
        comparison=comparison,
    )
    saved_path = run_store.save_run(persisted)

    modeled_total = (
        f"{quantize_currency(comparison.agent_modeled_total_cost)} {scenario.currency}"
        if comparison.agent_modeled_total_cost is not None
        else "unavailable (token rates not configured)"
    )
    print(f"Run saved: {run_id} ({saved_path})")
    print(f"  Scenario: {scenario.scenario_id} v{scenario.scenario_version}")
    print(f"  Provider/Model: {exec_rec.provider_id}:{exec_rec.model_display_name}")
    print(f"  Status: {exec_rec.status}")
    print(
        f"  Measured tokens: input={exec_rec.input_tokens} ({exec_rec.input_token_source}), "
        f"output={exec_rec.output_tokens} ({exec_rec.output_token_source})"
    )
    print(f"  Agent non-token subtotal: {quantize_currency(comparison.agent_non_token_cost)} {scenario.currency}")
    print(f"  Agent modeled total cost: {modeled_total}")
    return 0 if exec_rec.status == "completed" else 1


def _handle_runs(args: argparse.Namespace, run_store: RunStore) -> int:
    if args.runs_cmd == "list":
        runs = run_store.list_runs()
        if not runs:
            print("No runs recorded.")
            return 0
        for rec in runs:
            ex = rec["execution_record"]
            print(
                f"{rec['run_id']}\t{rec['scenario']['scenario_id']}\t"
                f"{rec['provider_id']}:{rec['model_identity']['model_name']}\t"
                f"{ex['status']}\t{rec['created_at_utc']}"
            )
        return 0

    if args.runs_cmd == "show":
        rec = run_store.load_run(args.run_id)
        if not args.include_content:
            rec = dict(rec)
            req = dict(rec.get("execution_request", {}))
            req.pop("prompt", None)
            req.pop("system_prompt", None)
            req["content_omitted"] = True
            rec["execution_request"] = req
            ex = dict(rec.get("execution_record", {}))
            ex.pop("response_text", None)
            rec["execution_record"] = ex
        print(json.dumps(rec, indent=2, sort_keys=True, default=str))
        return 0
    return 2


def _handle_compare(args: argparse.Namespace, run_store: RunStore) -> int:
    runs = [run_store.load_run(rid) for rid in args.run_ids]
    comp = build_run_comparison_record(runs)
    path = run_store.save_comparison(comp)
    print(f"Comparison saved: {comp['comparison_id']} ({path})")
    for s in comp["runs"]:
        print(
            f"  - {s['run_id']}: {s['provider_id']}:{s['model_name']} "
            f"[status={s['execution_status']}, tokens={s['measured_input_tokens']}/{s['measured_output_tokens']}, "
            f"non_token={s['agent_non_token_cost']}, total={s['agent_modeled_total_cost'] or 'unavailable'}]"
        )
    return 0


def _handle_report(args: argparse.Namespace, run_store: RunStore) -> int:
    target = args.target_id
    if target.startswith("cmp-"):
        record = run_store.load_comparison(target)
        rendered = (
            render_comparison_markdown(record)
            if args.format == "markdown"
            else render_comparison_json(record)
        )
    else:
        record = run_store.load_run(target)
        rendered = (
            render_run_markdown(record)
            if args.format == "markdown"
            else render_run_json(record)
        )

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"Report written to {out_path}")
    else:
        print(rendered, end="" if rendered.endswith("\n") else "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
