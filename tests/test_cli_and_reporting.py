"""End-to-end deterministic tests for `swe` CLI, comparison, and reporting."""

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from synthetic_work_economics.cli import main
from synthetic_work_economics.ollama import OllamaClient, OllamaProvider
from synthetic_work_economics.providers.base import ProviderError


def _make_mock_factory(*, fail_connection: bool = False):
    def transport(method: str, url: str, payload, timeout: float):
        if fail_connection:
            raise ProviderError("Connection to Ollama failed: connection refused")
        if url.endswith("/api/tags"):
            return 200, json.dumps(
                {
                    "models": [
                        {
                            "name": "llama3.2:latest",
                            "digest": "sha256:111",
                            "details": {"parameter_size": "3B", "quantization_level": "Q4_K_M"},
                        },
                        {
                            "name": "qwen2.5:14b",
                            "digest": "sha256:222",
                            "details": {"parameter_size": "14B", "quantization_level": "Q4_0"},
                        },
                    ]
                }
            )
        if url.endswith("/api/generate"):
            model = payload["model"]
            if model == "llama3.2:latest":
                return 200, json.dumps(
                    {
                        "model": model,
                        "response": "SECRET_MODEL_OUTPUT_A",
                        "done": True,
                        "prompt_eval_count": 1400,
                        "eval_count": 300,
                        "total_duration": 400_000_000,
                    }
                )
            return 200, json.dumps(
                {
                    "model": model,
                    "response": "SECRET_MODEL_OUTPUT_B",
                    "done": True,
                    "prompt_eval_count": 1600,
                    "eval_count": 450,
                    "total_duration": 750_000_000,
                }
            )
        return 404, '{"error": "not found"}'

    def factory(provider_id: str, config):
        return OllamaProvider(OllamaClient(transport=transport))

    return factory


class CliAndReportingTests(unittest.TestCase):
    def test_ollama_runtime_version_is_read_when_available(self) -> None:
        client = OllamaClient(transport=lambda method, url, payload, timeout: (200, '{"version":"0.13.2"}'))
        self.assertEqual(client.runtime_version(), "0.13.2")

    def test_ollama_runtime_version_missing_is_reported_as_provider_error(self) -> None:
        client = OllamaClient(transport=lambda method, url, payload, timeout: (200, "{}"))
        with self.assertRaises(ProviderError):
            client.runtime_version()

    def _run_cli(self, argv: list[str], *, fail_connection: bool = False) -> tuple[int, str, str]:
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            code = main(argv, provider_factory=_make_mock_factory(fail_connection=fail_connection))
        return code, out_buf.getvalue(), err_buf.getvalue()

    def test_help_and_scenario_commands(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            self._run_cli(["--help"])
        self.assertEqual(ctx.exception.code, 0)

        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = self._run_cli(["--config-dir", tmp, "scenario", "list"])
            self.assertEqual(code, 0)
            self.assertIn("invoice-processing", out)

            code, out, _ = self._run_cli(["--config-dir", tmp, "scenario", "show", "invoice-processing"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data["scenario_id"], "invoice-processing")
            self.assertEqual(data["workload_volume"], 100)

    def test_full_cli_workflow_model_comparison_and_reproducible_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Discover and inspect models
            code, out, _ = self._run_cli(["--config-dir", tmp, "models", "discover"])
            self.assertEqual(code, 0)
            self.assertIn("llama3.2:latest", out)
            self.assertIn("qwen2.5:14b", out)

            code, out, _ = self._run_cli(["--config-dir", tmp, "models", "list"])
            self.assertEqual(code, 0)
            self.assertIn("unconfigured", out)

            # 2. Configure explicit $0 rate on qwen2.5:14b, leave llama3.2:latest unconfigured
            code, out, _ = self._run_cli(
                ["--config-dir", tmp, "config", "set-rate", "qwen2.5:14b", "--input", "0", "--output", "0"]
            )
            self.assertEqual(code, 0)

            code, out, _ = self._run_cli(["--config-dir", tmp, "models", "show", "qwen2.5:14b"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["cost_profile"]["input_rate_per_million_tokens"], "0")

            code, out, _ = self._run_cli(["--config-dir", tmp, "config", "show"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["config_dir"], str(Path(tmp).resolve()))

            # 3. Execute same scenario against two models
            code, out_a, _ = self._run_cli(
                [
                    "--config-dir",
                    tmp,
                    "run",
                    "invoice-processing",
                    "--provider",
                    "ollama",
                    "--model",
                    "llama3.2:latest",
                    "--prompt",
                    "SENSITIVE_PROMPT_TEXT",
                ]
            )
            self.assertEqual(code, 0)
            self.assertNotIn("SENSITIVE_PROMPT_TEXT", out_a)
            self.assertNotIn("SECRET_MODEL_OUTPUT_A", out_a)
            self.assertIn("unavailable (token rates not configured)", out_a)

            code, out_b, _ = self._run_cli(
                [
                    "--config-dir",
                    tmp,
                    "run",
                    "invoice-processing",
                    "--provider",
                    "ollama",
                    "--model",
                    "qwen2.5:14b",
                ]
            )
            self.assertEqual(code, 0)
            self.assertIn("232.00 USD", out_b)

            # 4. List runs and verify privacy-preserving `runs show`
            code, list_out, _ = self._run_cli(["--config-dir", tmp, "runs", "list"])
            self.assertEqual(code, 0)
            run_ids = [line.split("\t")[0] for line in list_out.strip().splitlines()]
            self.assertEqual(len(run_ids), 2)

            code, show_redacted, _ = self._run_cli(["--config-dir", tmp, "runs", "show", run_ids[0]])
            self.assertEqual(code, 0)
            self.assertNotIn("SECRET_MODEL_OUTPUT", show_redacted)
            self.assertNotIn("SENSITIVE_PROMPT_TEXT", show_redacted)

            # 5. Compare runs
            code, cmp_out, _ = self._run_cli(["--config-dir", tmp, "compare", run_ids[0], run_ids[1]])
            self.assertEqual(code, 0)
            cmp_id = cmp_out.splitlines()[0].split()[2]
            self.assertTrue(cmp_id.startswith("cmp-"))

            # 6. Generate reproducible reports WITHOUT calling provider (fail_connection=True!)
            code, md1, _ = self._run_cli(
                ["--config-dir", tmp, "report", cmp_id, "--format", "markdown"],
                fail_connection=True,
            )
            self.assertEqual(code, 0)
            code, md2, _ = self._run_cli(
                ["--config-dir", tmp, "report", cmp_id, "--format", "markdown"],
                fail_connection=True,
            )
            self.assertEqual(code, 0)
            self.assertEqual(md1, md2)
            self.assertIn("Agent non-token subtotal", md1)
            self.assertIn("unavailable (not configured)", md1)

            report_file = Path(tmp) / "out.json"
            code, _, _ = self._run_cli(
                [
                    "--config-dir",
                    tmp,
                    "report",
                    cmp_id,
                    "--format",
                    "json",
                    "--output",
                    str(report_file),
                ],
                fail_connection=True,
            )
            self.assertEqual(code, 0)
            parsed = json.loads(report_file.read_text(encoding="utf-8"))
            self.assertEqual(parsed["report_type"], "comparison_report")
            self.assertEqual(len(parsed["runs"]), 2)

    def test_ollama_unavailable_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, _, err = self._run_cli(
                ["--config-dir", tmp, "models", "discover"],
                fail_connection=True,
            )
            self.assertEqual(code, 1)
            self.assertIn("Error:", err)


if __name__ == "__main__":
    unittest.main()
