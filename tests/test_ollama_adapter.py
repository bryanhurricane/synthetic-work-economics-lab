"""Mocked unit tests for Ollama HTTP client and OllamaProvider adapter."""

import json
import sys
from decimal import Decimal
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.ollama import OllamaClient, OllamaProvider
from synthetic_work_economics.providers.base import ExecutionRequest, ProviderError


class _MockTransport:
    def __init__(self, routes: dict[tuple[str, str], tuple[int, str] | Exception]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []
        self.payloads: list[tuple[str, str, object]] = []

    def __call__(self, method: str, url: str, payload, timeout: float) -> tuple[int, str]:
        self.calls.append((method, url))
        self.payloads.append((method, url, payload))
        key = (method, url)
        if key not in self.routes:
            return 404, json.dumps({"error": f"unmocked route {method} {url}"})
        outcome = self.routes[key]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class OllamaAdapterTests(unittest.TestCase):
    def test_optional_context_window_and_zero_seed_reach_ollama_payload(self) -> None:
        transport = _MockTransport({
            ("POST", "http://localhost:11434/api/generate"): (200, json.dumps({"response": "{}", "done": True})),
        })
        provider = OllamaProvider(OllamaClient(transport=transport))
        legacy = ExecutionRequest("work", "legacy", "model", "prompt", None, "generate", 0.0, 100, {"format": "json"})
        provider.execute(legacy)
        legacy_payload = transport.payloads[-1][2]
        self.assertNotIn("seed", legacy_payload.get("options", {}))
        self.assertNotIn("num_ctx", legacy_payload.get("options", {}))
        configured = ExecutionRequest("work", "configured", "model", "prompt", None, "generate", 0.0, 100, {}, context_window=4096, seed=0)
        provider.execute(configured)
        configured_payload = transport.payloads[-1][2]
        self.assertEqual(configured_payload["options"]["num_ctx"], 4096)
        self.assertEqual(configured_payload["options"]["seed"], 0)

    def _tags_payload(self) -> str:
        return json.dumps(
            {
                "models": [
                    {
                        "name": "llama3.2:latest",
                        "digest": "sha256:aaa111",
                        "details": {
                            "family": "llama",
                            "parameter_size": "3B",
                            "quantization_level": "Q4_K_M",
                        },
                    },
                    {
                        "name": "qwen2.5:14b",
                        "digest": "sha256:bbb222",
                        "details": {
                            "family": "qwen2",
                            "parameter_size": "14B",
                            "quantization_level": "Q4_0",
                        },
                    },
                ]
            }
        )

    def test_discovery_is_read_only_and_normalizes_metadata(self) -> None:
        transport = _MockTransport(
            {("GET", "http://localhost:11434/api/tags"): (200, self._tags_payload())}
        )
        provider = OllamaProvider(OllamaClient(transport=transport))
        models = provider.list_models()

        self.assertEqual(len(models), 2)
        self.assertEqual(models[0].provider, "ollama")
        self.assertEqual(models[0].model_name, "llama3.2:latest")
        self.assertEqual(models[0].model_tag, "latest")
        self.assertEqual(models[0].digest, "sha256:aaa111")
        self.assertEqual(models[0].parameter_size, "3B")
        self.assertEqual(models[0].quantization, "Q4_K_M")

        for _, url in transport.calls:
            for forbidden in ("/api/pull", "/api/delete", "/api/create", "/api/copy"):
                self.assertNotIn(forbidden, url)

    def test_select_model_succeeds_or_raises_for_missing(self) -> None:
        transport = _MockTransport(
            {("GET", "http://localhost:11434/api/tags"): (200, self._tags_payload())}
        )
        provider = OllamaProvider(OllamaClient(transport=transport))
        selected = provider.select_model("qwen2.5:14b")
        self.assertEqual(selected.digest, "sha256:bbb222")

        with self.assertRaises(ProviderError):
            provider.select_model("nonexistent:latest")

    def test_native_tokenization_feature_detection_and_graceful_fallback(self) -> None:
        supported_transport = _MockTransport(
            {
                ("GET", "http://localhost:11434/api/tags"): (200, self._tags_payload()),
                ("POST", "http://localhost:11434/api/tokenize"): (
                    200,
                    json.dumps({"tokens": [101, 202, 303, 404]}),
                ),
            }
        )
        p_supported = OllamaProvider(OllamaClient(transport=supported_transport))
        caps = p_supported.detect_capabilities()
        self.assertTrue(caps.supports_native_tokenization)
        self.assertEqual(caps.tokenization_endpoint, "/api/tokenize")
        est = p_supported.estimate_tokens("llama3.2:latest", "hello world")
        self.assertTrue(est.available)
        self.assertEqual(est.token_count, 4)
        self.assertEqual(est.source, "provider_native")

        unsupported_transport = _MockTransport(
            {
                ("GET", "http://localhost:11434/api/tags"): (200, self._tags_payload()),
                ("POST", "http://localhost:11434/api/tokenize"): (404, "404 page not found"),
            }
        )
        p_unsupported = OllamaProvider(OllamaClient(transport=unsupported_transport))
        caps2 = p_unsupported.detect_capabilities()
        self.assertFalse(caps2.supports_native_tokenization)
        self.assertIsNone(caps2.tokenization_endpoint)
        est2 = p_unsupported.estimate_tokens("llama3.2:latest", "hello world")
        self.assertFalse(est2.available)
        self.assertIsNone(est2.token_count)
        self.assertEqual(est2.source, "unavailable")

    def test_execute_generate_and_chat_normalize_tokens_and_timings(self) -> None:
        transport = _MockTransport(
            {
                ("POST", "http://localhost:11434/api/generate"): (
                    200,
                    json.dumps(
                        {
                            "model": "llama3.2:latest",
                            "response": "APPROVE",
                            "done": True,
                            "prompt_eval_count": 120,
                            "eval_count": 30,
                            "total_duration": 500_000_000,
                            "load_duration": 50_000_000,
                            "prompt_eval_duration": 150_000_000,
                            "eval_duration": 300_000_000,
                            "done_reason": "stop",
                        }
                    ),
                ),
                ("POST", "http://localhost:11434/api/chat"): (
                    200,
                    json.dumps(
                        {
                            "model": "qwen2.5:14b",
                            "message": {"role": "assistant", "content": "OK"},
                            "done": True,
                            "prompt_eval_count": 200,
                            "eval_count": 40,
                            "total_duration": 800_000_000,
                        }
                    ),
                ),
            }
        )
        provider = OllamaProvider(OllamaClient(transport=transport))

        gen_rec = provider.execute(
            ExecutionRequest(
                workload_id="w1",
                run_id="r1",
                model_name="llama3.2:latest",
                prompt="Classify invoice",
                mode="generate",
                metadata={"model_digest": "sha256:discovered", "parameter_size": "3B", "quantization": "Q4_K_M", "runtime_configuration": {"temperature": 0.0}},
            )
        )
        self.assertEqual(gen_rec.status, "completed")
        self.assertEqual(gen_rec.input_tokens, 120)
        self.assertEqual(gen_rec.output_tokens, 30)
        self.assertEqual(gen_rec.input_token_source, "provider_native")
        self.assertEqual(gen_rec.output_token_source, "provider_native")
        self.assertEqual(gen_rec.total_duration_ms, Decimal("500"))
        self.assertEqual(gen_rec.load_duration_ms, Decimal("50"))
        self.assertEqual(gen_rec.prompt_eval_duration_ms, Decimal("150"))
        self.assertEqual(gen_rec.generation_duration_ms, Decimal("300"))
        self.assertEqual(gen_rec.response_text, "APPROVE")
        self.assertEqual(gen_rec.termination_reason, "stop")
        from synthetic_work_economics.experiments.invoice_processing import contract_to_dict
        self.assertEqual(contract_to_dict(gen_rec)["termination_reason"], "stop")
        self.assertIsNotNone(gen_rec.client_elapsed_ms)
        self.assertEqual(gen_rec.model_parameter_size, "3B")
        self.assertEqual(gen_rec.model_quantization, "Q4_K_M")
        self.assertEqual(gen_rec.runtime_configuration, {"temperature": 0.0})
        self.assertEqual(gen_rec.model_version_or_digest, "sha256:discovered")

        chat_rec = provider.execute(
            ExecutionRequest(
                workload_id="w1",
                run_id="r2",
                model_name="qwen2.5:14b",
                prompt="Classify invoice",
                mode="chat",
            )
        )
        self.assertEqual(chat_rec.status, "completed")
        self.assertEqual(chat_rec.input_tokens, 200)
        self.assertEqual(chat_rec.output_tokens, 40)
        self.assertEqual(chat_rec.total_duration_ms, Decimal("800"))
        self.assertIsNone(chat_rec.load_duration_ms)
        self.assertIsNone(chat_rec.prompt_eval_duration_ms)
        self.assertIsNone(chat_rec.generation_duration_ms)
        self.assertEqual(chat_rec.response_text, "OK")

    def test_native_termination_reason_and_client_timeout_are_distinct(self):
        provider = OllamaProvider(OllamaClient(transport=_MockTransport({
            ("POST", "http://localhost:11434/api/generate"): (200, json.dumps({"response": "partial", "done": False, "done_reason": "length"})),
        })))
        interrupted = provider.execute(ExecutionRequest("w", "length", "local-model", "prompt"))
        self.assertEqual(interrupted.status, "interrupted")
        self.assertEqual(interrupted.termination_reason, "length")
        timeout_provider = OllamaProvider(OllamaClient(transport=_MockTransport({
            ("POST", "http://localhost:11434/api/generate"): TimeoutError("deadline"),
        })))
        timed_out = timeout_provider.execute(ExecutionRequest("w", "timeout", "local-model", "prompt"))
        self.assertEqual(timed_out.status, "error")
        self.assertEqual(timed_out.error_type, "ClientTimeout")
        self.assertIsNone(timed_out.termination_reason)

    def test_missing_optional_fields_and_error_cases_are_handled_cleanly(self) -> None:
        transport = _MockTransport(
            {
                ("POST", "http://localhost:11434/api/generate"): (
                    200,
                    json.dumps({"model": "llama3.2:latest", "response": "partial", "done": False}),
                )
            }
        )
        provider = OllamaProvider(OllamaClient(transport=transport))
        interrupted = provider.execute(
            ExecutionRequest(workload_id="w1", run_id="r-int", model_name="llama3.2:latest", prompt="hi")
        )
        self.assertEqual(interrupted.status, "interrupted")
        self.assertIsNone(interrupted.input_tokens)
        self.assertEqual(interrupted.input_token_source, "unavailable")
        self.assertEqual(interrupted.error_type, "InterruptedExecution")

        conn_err_provider = OllamaProvider(
            OllamaClient(
                transport=_MockTransport(
                    {
                        ("POST", "http://localhost:11434/api/generate"): ProviderError(
                            "Connection refused"
                        )
                    }
                )
            )
        )
        err_rec = conn_err_provider.execute(
            ExecutionRequest(workload_id="w1", run_id="r-err", model_name="llama3.2:latest", prompt="hi")
        )
        self.assertEqual(err_rec.status, "error")
        self.assertEqual(err_rec.error_type, "ProviderError")
        self.assertIsNone(err_rec.input_tokens)
        self.assertIsNotNone(err_rec.client_elapsed_ms)

        malformed_provider = OllamaProvider(
            OllamaClient(
                transport=_MockTransport(
                    {("POST", "http://localhost:11434/api/generate"): (200, "{not-json")}
                )
            )
        )
        mal_rec = malformed_provider.execute(
            ExecutionRequest(workload_id="w1", run_id="r-mal", model_name="llama3.2:latest", prompt="hi")
        )
        self.assertEqual(mal_rec.status, "error")

        missing_model_provider = OllamaProvider(
            OllamaClient(
                transport=_MockTransport(
                    {("POST", "http://localhost:11434/api/generate"): (404, '{"error":"model not found"}')}
                )
            )
        )
        unavail_rec = missing_model_provider.execute(
            ExecutionRequest(workload_id="w1", run_id="r-404", model_name="missing:latest", prompt="hi")
        )
        self.assertEqual(unavail_rec.status, "unavailable")
        self.assertEqual(unavail_rec.error_type, "ModelUnavailable")


if __name__ == "__main__":
    unittest.main()
