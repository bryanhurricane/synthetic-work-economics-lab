"""Tests for provider-neutral contract, registry, model substitution, and economics integration."""

import json
import sys
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.economics.compare import compare_workflows
from synthetic_work_economics.economics.costs import quantize_currency
from synthetic_work_economics.models import ModelCostProfile, ModelIdentity
from synthetic_work_economics.ollama import OllamaClient, OllamaProvider
from synthetic_work_economics.providers import (
    ExecutionRecord,
    ExecutionRequest,
    ModelProvider,
    ModelRegistry,
    ProviderCapabilities,
    TokenEstimate,
)
from synthetic_work_economics.scenarios.loader import load_scenario

INVOICE_SCENARIO_PATH = (
    Path(__file__).resolve().parents[1] / "examples" / "invoice_processing" / "scenario.json"
)
ECONOMICS_DIR = Path(__file__).resolve().parents[1] / "src" / "synthetic_work_economics" / "economics"


class _MockFrontierProvider:
    """Minimal mock frontier provider verifying provider-neutral interface."""

    @property
    def provider_id(self) -> str:
        return "frontier-mock"

    def list_models(self) -> list[ModelIdentity]:
        return [ModelIdentity(provider=self.provider_id, model_name="frontier-alpha", model_tag="v1")]

    def select_model(self, model_name: str) -> ModelIdentity:
        return ModelIdentity(provider=self.provider_id, model_name=model_name, model_tag="v1")

    def detect_capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            provider_id=self.provider_id,
            supports_native_tokenization=False,
        )

    def estimate_tokens(self, model_name: str, text: str) -> TokenEstimate:
        return TokenEstimate(
            provider_id=self.provider_id,
            model_name=model_name,
            token_count=None,
            source="unavailable",
            available=False,
            reason="preflight tokenization not exposed",
        )

    def execute(self, request: ExecutionRequest) -> ExecutionRecord:
        return ExecutionRecord(
            provider_id=self.provider_id,
            provider_model_id=request.model_name,
            model_display_name=request.model_name,
            model_version_or_digest="v1",
            input_tokens=1600,
            output_tokens=300,
            input_token_source="provider_native",
            output_token_source="provider_native",
            prompt_eval_duration_ms=None,
            generation_duration_ms=None,
            total_duration_ms=Decimal("420"),
            load_duration_ms=None,
            status="completed",
            timestamp_utc="2026-12-19T00:00:00+00:00",
            workload_id=request.workload_id,
            run_id=request.run_id,
            response_text="OK",
        )


class ProviderContractAndIntegrationTests(unittest.TestCase):
    def test_economics_package_has_no_ollama_dependency(self) -> None:
        for py_file in ECONOMICS_DIR.glob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            self.assertNotIn("ollama", content.lower(), f"ollama reference found in {py_file.name}")

    def test_registry_separates_discovery_from_pricing_and_preserves_rates(self) -> None:
        registry = ModelRegistry()
        ident = ModelIdentity(provider="ollama", model_name="llama3.2:latest", digest="sha256:1")
        registry.register_model(ident)
        self.assertIsNone(registry.get_cost_profile("ollama", "llama3.2:latest"))

        profile = ModelCostProfile(
            model_identity=ident,
            currency="USD",
            input_rate_per_million_tokens=Decimal("0"),
            output_rate_per_million_tokens=Decimal("0"),
            rate_source="user-defined",
        )
        registry.set_cost_profile(profile)

        # Rediscovering with updated digest must preserve configured cost profile.
        registry.register_model(
            ModelIdentity(provider="ollama", model_name="llama3.2:latest", digest="sha256:2")
        )
        self.assertEqual(registry.get_identity("ollama", "llama3.2:latest").digest, "sha256:2")
        self.assertEqual(
            registry.get_cost_profile("ollama", "llama3.2:latest").input_rate_per_million_tokens,
            Decimal("0"),
        )

    def test_dynamic_model_substitution_without_modifying_scenario(self) -> None:
        scenario = load_scenario(INVOICE_SCENARIO_PATH)

        def transport(method: str, url: str, payload, timeout: float):
            if url.endswith("/api/tags"):
                return 200, json.dumps(
                    {
                        "models": [
                            {"name": "llama3.2:latest", "digest": "sha256:111"},
                            {"name": "qwen2.5:14b", "digest": "sha256:222"},
                        ]
                    }
                )
            model = payload["model"]
            if model == "llama3.2:latest":
                return 200, json.dumps(
                    {
                        "model": model,
                        "done": True,
                        "prompt_eval_count": 1400,
                        "eval_count": 320,
                        "total_duration": 300_000_000,
                    }
                )
            return 200, json.dumps(
                {
                    "model": model,
                    "done": True,
                    "prompt_eval_count": 1550,
                    "eval_count": 410,
                    "total_duration": 650_000_000,
                }
            )

        ollama = OllamaProvider(OllamaClient(transport=transport))
        frontier = _MockFrontierProvider()
        self.assertIsInstance(ollama, ModelProvider)
        self.assertIsInstance(frontier, ModelProvider)

        results = []
        for provider, model_name, rate_in, rate_out in (
            (ollama, "llama3.2:latest", None, None),
            (ollama, "qwen2.5:14b", Decimal("0"), Decimal("0")),
            (frontier, "frontier-alpha", Decimal("3.00"), Decimal("15.00")),
        ):
            ident = provider.select_model(model_name)
            rec = provider.execute(
                ExecutionRequest(
                    workload_id=scenario.scenario_id,
                    run_id=f"run-{ident.provider}-{ident.model_name}",
                    model_name=ident.model_name,
                    prompt="Process synthetic invoice",
                )
            )
            profile = (
                ModelCostProfile(
                    model_identity=ident,
                    currency="USD",
                    input_rate_per_million_tokens=rate_in,
                    output_rate_per_million_tokens=rate_out,
                    rate_source="user-defined",
                )
                if rate_in is not None
                else None
            )
            results.append(compare_workflows(scenario, profile, execution_records=[rec]))

        # Non-token subtotal and human workflow cost remain invariant across model substitutions.
        for res in results:
            self.assertEqual(quantize_currency(res.human_workflow_cost_agent), Decimal("192.00"))
            self.assertEqual(quantize_currency(res.agent_non_token_cost), Decimal("232.00"))

        # Unconfigured model keeps modeled total unavailable while still recording measured tokens.
        self.assertIsNone(results[0].agent_modeled_total_cost)
        self.assertEqual(results[0].measured_inference["measured_input_tokens"], 1400)
        self.assertEqual(results[0].measured_inference["measured_output_tokens"], 320)
        self.assertIsNone(results[0].measured_inference["measured_token_cost"])

        # Zero-assumed Ollama model records $232.00 total and its own measured tokens.
        self.assertEqual(quantize_currency(results[1].agent_modeled_total_cost), Decimal("232.00"))
        self.assertEqual(results[1].measured_inference["measured_input_tokens"], 1550)
        self.assertEqual(results[1].measured_inference["measured_output_tokens"], 410)

        # Frontier mock model computes both theoretical and measured token cost cleanly.
        self.assertEqual(results[2].measured_inference["provider_ids"], ["frontier-mock"])
        self.assertEqual(results[2].measured_inference["measured_input_tokens"], 1600)
        self.assertEqual(results[2].measured_inference["measured_output_tokens"], 300)
        self.assertEqual(results[2].measured_inference["measured_token_cost"], Decimal("0.009300"))


if __name__ == "__main__":
    unittest.main()
