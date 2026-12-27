"""Deterministic tests for local JSON configuration and run persistence."""

import json
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.config import ConfigStore
from synthetic_work_economics.economics.compare import compare_workflows
from synthetic_work_economics.models import ModelIdentity, ValidationError
from synthetic_work_economics.providers.base import ExecutionRecord, ExecutionRequest
from synthetic_work_economics.scenarios.loader import load_scenario
from synthetic_work_economics.storage import RunStore, serialize_run_record

INVOICE_SCENARIO_PATH = (
    Path(__file__).resolve().parents[1] / "examples" / "invoice_processing" / "scenario.json"
)


class ConfigAndStorageTests(unittest.TestCase):
    def test_missing_vs_explicit_zero_rates_and_credential_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(tmp)
            store.ensure_initialized()
            store.save_discovered_models(
                [ModelIdentity(provider="ollama", model_name="llama3.2:latest", digest="sha256:1")]
            )
            self.assertIsNone(store.get_cost_profile("ollama", "llama3.2:latest"))

            profile = store.set_rate(
                provider="ollama",
                model_id="llama3.2:latest",
                input_rate="0",
                output_rate="0",
            )
            self.assertTrue(profile.has_configured_rates)
            self.assertEqual(profile.input_rate_per_million_tokens, Decimal("0"))

            # Rediscovery must preserve existing rate profile.
            store.save_discovered_models(
                [ModelIdentity(provider="ollama", model_name="llama3.2:latest", digest="sha256:2")]
            )
            loaded = store.get_cost_profile("ollama", "llama3.2:latest")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.input_rate_per_million_tokens, Decimal("0"))

            # Reject plaintext credentials in config.json.
            store.config_path.write_text(json.dumps({"api_key": "sk-secret"}), encoding="utf-8")
            with self.assertRaises(ValidationError):
                store.load_config()

    def test_run_persistence_immutability_and_interrupted_runs(self) -> None:
        scenario = load_scenario(INVOICE_SCENARIO_PATH)
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(tmp)
            run_store = RunStore(store)
            req = ExecutionRequest(
                workload_id=scenario.scenario_id,
                run_id="run-int-001",
                model_name="llama3.2:latest",
                prompt="test prompt",
            )
            exec_rec = ExecutionRecord(
                provider_id="ollama",
                provider_model_id="llama3.2:latest",
                model_display_name="llama3.2:latest",
                model_version_or_digest=None,
                input_tokens=None,
                output_tokens=None,
                input_token_source="unavailable",
                output_token_source="unavailable",
                prompt_eval_duration_ms=None,
                generation_duration_ms=None,
                total_duration_ms=None,
                load_duration_ms=None,
                status="interrupted",
                timestamp_utc="2026-12-19T00:00:00+00:00",
                workload_id=scenario.scenario_id,
                run_id="run-int-001",
                error_type="InterruptedExecution",
                error_message="done=false",
            )
            comp = compare_workflows(scenario, None, execution_records=[exec_rec], run_id="run-int-001")
            payload = serialize_run_record(
                run_id="run-int-001",
                created_at_utc="2026-12-19T00:00:00+00:00",
                scenario=scenario,
                scenario_sha256="abc123",
                request=req,
                execution_record=exec_rec,
                cost_profile=None,
                comparison=comp,
            )
            run_store.save_run(payload)
            with self.assertRaises(FileExistsError):
                run_store.save_run(payload)

            loaded = run_store.load_run("run-int-001")
            self.assertEqual(loaded["execution_record"]["status"], "interrupted")
            self.assertEqual(loaded["execution_record"]["error_type"], "InterruptedExecution")


if __name__ == "__main__":
    unittest.main()
