"""Handoff 2O platform and Ollama management regression coverage."""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore, new_session
from synthetic_work_economics.experiments.invoice_processing.workbench import SessionConflictError
from synthetic_work_economics.ollama import (
    OllamaClient,
    OllamaOperationBusy,
    OllamaOperationCoordinator,
    check_ollama_readiness,
    endpoint_is_local,
    list_managed_models,
    parse_managed_model,
    validate_model_identifier,
)
from synthetic_work_economics.providers.base import ProviderError


class OllamaReadinessAndManagementTests(unittest.TestCase):
    def test_local_readiness_states_and_remote_unknown_installation(self):
        unreachable = lambda *_: (_ for _ in ()).throw(ProviderError("offline"))
        installed = check_ollama_readiness("http://localhost:11434", client=OllamaClient(transport=unreachable), installation_detector=lambda: (True, "CLI"))
        missing = check_ollama_readiness("http://127.0.0.1:11434", client=OllamaClient(transport=unreachable), installation_detector=lambda: (False, None))
        remote = check_ollama_readiness("https://ollama.example:11434", client=OllamaClient(transport=unreachable), installation_detector=lambda: self.fail("remote install state must not be inferred"))
        self.assertEqual(installed.status, "local_installed_service_unavailable")
        self.assertEqual(missing.status, "local_not_detected")
        self.assertEqual(remote.status, "remote_unreachable")
        self.assertIsNone(remote.local_install_detected)
        self.assertTrue(endpoint_is_local("http://[::1]:11434"))
        self.assertFalse(endpoint_is_local("https://ollama.example:11434"))

    def test_available_service_with_no_models_and_inventory_failure(self):
        def transport(method, url, payload, timeout):
            if url.endswith("/api/version"):
                return 200, '{"version":"0.6.2"}'
            if url.endswith("/api/tags"):
                return 200, '{"models":[]}'
            raise AssertionError(url)
        ready = check_ollama_readiness(client=OllamaClient(transport=transport), installation_detector=lambda: (True, "CLI"))
        self.assertEqual((ready.status, ready.version, ready.model_count), ("available_no_models", "0.6.2", 0))
        broken = OllamaClient(transport=lambda method, url, payload, timeout: (200, '{"version":"v"}') if url.endswith("/api/version") else (500, "blocked"))
        self.assertEqual(check_ollama_readiness(client=broken, installation_detector=lambda: (True, "CLI")).status, "inventory_unavailable")

    def test_model_metadata_preserves_unknowns_and_actual_size(self):
        model = parse_managed_model(
            {"name": "gemma3:4b", "digest": "sha256:abc", "size": 4_250_000_000, "details": {"family": "gemma3", "parameter_size": "4.3B", "quantization_level": "Q4_K_M"}},
            {"model_info": {"general.architecture": "gemma3", "general.parameter_count": 4_300_000_000, "gemma3.context_length": 131072}},
        )
        self.assertEqual(model.disk_size_gb, 4.25)
        self.assertEqual(model.parameter_size, "4.3B")
        self.assertEqual(model.quantization, "Q4_K_M")
        self.assertEqual(model.context_length, 131072)
        unknown = parse_managed_model({"name": "x:latest"})
        self.assertIsNone(unknown.size_bytes)
        self.assertIsNone(unknown.parameter_size)

    def test_inventory_keeps_model_when_detail_lookup_fails(self):
        client = OllamaClient(transport=lambda method, url, payload, timeout: (200, '{"models":[{"name":"x:latest","size":0}]}'))
        models = list_managed_models(client, detail_loader=lambda _: (_ for _ in ()).throw(ProviderError("show unavailable")))
        self.assertEqual(models[0].name, "x:latest")
        self.assertIn("show unavailable", models[0].metadata_error)
        self.assertEqual(models[0].size_bytes, 0)

    def test_pull_stream_reports_progress_and_rejects_failed_or_interrupted_download(self):
        events = [json.dumps({"status": "pulling", "total": 100, "completed": 50}), json.dumps({"status": "success"})]
        seen = []
        client = OllamaClient(stream_transport=lambda *args: (200, iter(events)))
        self.assertEqual(client.pull_model("gemma3:4b", seen.append)["status"], "success")
        self.assertEqual(seen[0]["completed"], 50)
        failed = OllamaClient(stream_transport=lambda *args: (200, iter([json.dumps({"error": "disk full"})])))
        with self.assertRaises(ProviderError): failed.pull_model("gemma3:4b")
        interrupted = OllamaClient(stream_transport=lambda *args: (200, iter([json.dumps({"status": "pulling"})])))
        with self.assertRaisesRegex(ProviderError, "without a success"):
            interrupted.pull_model("gemma3:4b")

    def test_delete_and_identifier_validation(self):
        calls = []
        client = OllamaClient(transport=lambda method, url, payload, timeout: (calls.append((method, payload)) or (200, "")))
        client.delete_model("gemma3:4b")
        self.assertEqual(calls, [("DELETE", {"model": "gemma3:4b"})])
        self.assertEqual(validate_model_identifier("  gemma3:4b "), "gemma3:4b")
        for invalid in ("", "../other", "name;rm", "https://bad"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_model_identifier(invalid)

    def test_management_and_inference_are_mutually_exclusive(self):
        coordinator = OllamaOperationCoordinator()
        with coordinator.inference("http://localhost:11434"):
            with self.assertRaises(OllamaOperationBusy):
                with coordinator.management("http://localhost:11434"):
                    pass
        with coordinator.management("http://localhost:11434"):
            with self.assertRaises(OllamaOperationBusy):
                with coordinator.inference("http://localhost:11434"):
                    pass


class PlatformPersistenceAndRestrictionsTests(unittest.TestCase):
    def test_concurrent_session_writes_allow_one_revision_and_reject_stale_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            original = new_session("practice", ["practice-001"], workflow_id="manual")
            store.save(original)
            first = store.load(original.session_id)
            second = store.load(original.session_id)
            first.settings["writer"] = "first"
            second.settings["writer"] = "second"
            barrier = threading.Barrier(2)
            results = []
            def save(session):
                barrier.wait()
                try:
                    store.save(session)
                    results.append("saved")
                except SessionConflictError:
                    results.append("conflict")
            threads = [threading.Thread(target=save, args=(first,)), threading.Thread(target=save, args=(second,))]
            for thread in threads: thread.start()
            for thread in threads: thread.join(timeout=5)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertCountEqual(results, ["saved", "conflict"])
            persisted = store.load(original.session_id)
            self.assertEqual(persisted.storage_revision, 2)
            self.assertIn(persisted.settings["writer"], {"first", "second"})

    def test_windows_lock_backend_uses_byte_range_lock_and_unlock(self):
        calls = []
        fake = type("FakeMsvcrt", (), {"LK_NBLCK": 1, "LK_UNLCK": 2, "locking": staticmethod(lambda fd, mode, count: calls.append((mode, count)))})
        import synthetic_work_economics.experiments.invoice_processing.workbench as workbench
        with tempfile.TemporaryFile(mode="w+b") as handle:
            with patch.object(workbench.os, "name", "nt"), patch.dict(sys.modules, {"msvcrt": fake}):
                with workbench._exclusive_session_lock(handle):
                    self.assertEqual(calls, [(1, 1)])
            self.assertEqual(calls, [(1, 1), (2, 1)])

    def test_public_demo_and_nonlocal_model_mutations_are_blocked(self):
        class State(dict): pass
        st = type("StateHolder", (), {"session_state": State()})()
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1", "SWE_DEMONSTRATION_ONLY": "0"}):
            self.assertIn("disabled", app._model_mutation_block(st, "http://localhost:11434"))
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "1"}):
            self.assertIn("disabled", app._model_mutation_block(st, "http://localhost:11434"))
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "0"}):
            self.assertIn("loopback", app._model_mutation_block(st, "http://ollama.internal:11434"))
            st.session_state["active_timer_key"] = "timer-practice-x-manual-practice-001"
            st.session_state["timer-practice-x-manual-practice-001"] = {"started": 10.0, "paused": False}
            self.assertIn("review interval", app._model_mutation_block(st, "http://localhost:11434", type("Ready", (), {"status": "available"})()))

    def test_persisted_open_interval_blocks_model_changes_after_reload(self):
        class State(dict): pass
        st = type("StateHolder", (), {"session_state": State()})()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "saved-session.json"
            path.write_text(json.dumps({"completed": {}, "review_intervals": {"practice-001": [{"status": "paused"}]}}))
            with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "0", "SWE_WORKBENCH_DIR": directory}):
                reason = app._model_mutation_block(st, "http://localhost:11434", type("Ready", (), {"status": "available"})())
                self.assertIn("saved-session", reason)

    def test_docker_distribution_is_nonroot_persistent_and_explicit_copy(self):
        root = Path(__file__).resolve().parents[1]
        dockerfile = (root / "Dockerfile").read_text()
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn('VOLUME ["/data/workbench"]', dockerfile)
        self.assertIn("COPY practice/invoice_processing/", dockerfile)
        self.assertIn("COPY LICENSE NOTICE ./", dockerfile)
        self.assertNotIn("COPY . /app", dockerfile)
        self.assertIn("SWE_WORKBENCH_DIR=/data/workbench", dockerfile)
        ignored = (root / ".dockerignore").read_text()
        self.assertIn("tests", ignored)
        self.assertIn("docs", ignored)
        self.assertIn("data", ignored)

    def test_practice_executor_carries_requested_context_window_and_zero_seed(self):
        from synthetic_work_economics.models import ModelIdentity
        from synthetic_work_economics.ollama import OllamaProvider
        model = ModelIdentity("ollama", "local-model:latest", digest="sha256:practice", parameter_size="4B", quantization="Q4_K_M")
        provider = OllamaProvider(OllamaClient(transport=lambda *_: (503, "unavailable")))
        executor = app._practice_agent_executor(
            provider, model,
            {"ollama_timeout_seconds": 180, "ollama_context_window": 4096, "ollama_seed": 0},
            None, None, "unknown",
        )
        self.assertEqual(executor.timeout_seconds, 180)
        self.assertEqual(executor.context_window, 4096)
        self.assertEqual(executor.seed, 0)


if __name__ == "__main__":
    unittest.main()
