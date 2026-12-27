"""Integration and operator-workflow regressions for Handoff 2O-R."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore, load_practice_invoices, new_session
from synthetic_work_economics.ollama import (
    ManagedModel,
    MODEL_CATALOG_SOURCE,
    MODEL_CATALOG_VERSION,
    OllamaOperationBusy,
    OllamaOperationCoordinator,
    available_model_catalog,
    normalize_endpoint,
    validate_model_identifier,
)


class _Context:
    def __enter__(self): return self
    def __exit__(self, *args): return False


class RoutingSidebar:
    def __init__(self, workspace): self.workspace = workspace
    def radio(self, *args, **kwargs): return self.workspace
    def caption(self, *args, **kwargs): pass
    def info(self, *args, **kwargs): pass
    def warning(self, *args, **kwargs): pass


class RoutingStreamlit:
    def __init__(self, workspace, state):
        self.sidebar = RoutingSidebar(workspace)
        self.session_state = state
    def set_page_config(self, *args, **kwargs): pass
    def title(self, *args, **kwargs): pass
    def caption(self, *args, **kwargs): pass
    def markdown(self, *args, **kwargs): pass
    def info(self, *args, **kwargs): pass
    def subheader(self, *args, **kwargs): pass
    def write(self, *args, **kwargs): pass
    def metric(self, *args, **kwargs): pass
    def button(self, *args, **kwargs): return False
    def selectbox(self, label, values, **kwargs): return values[0]
    def columns(self, count, **kwargs): return [_Context() for _ in range(count)]
    def expander(self, *args, **kwargs): return _Context()


class ManagerStreamlit:
    def __init__(self, *, state=None, selected=None, clicks=(), checkbox_values=None):
        self.session_state = state if state is not None else {}
        self.selected = selected or {}
        self.clicks = set(clicks)
        self.checkbox_values = checkbox_values or {}
        self.outputs = []
        self.selectboxes = {}
        self.buttons = {}
        self.reruns = 0
    def subheader(self, value, **kwargs): self.outputs.append(("subheader", value))
    def caption(self, value, **kwargs): self.outputs.append(("caption", value))
    def write(self, value, **kwargs): self.outputs.append(("write", str(value)))
    def markdown(self, value, **kwargs): self.outputs.append(("markdown", value))
    def info(self, value, **kwargs): self.outputs.append(("info", value))
    def warning(self, value, **kwargs): self.outputs.append(("warning", value))
    def error(self, value, **kwargs): self.outputs.append(("error", value))
    def success(self, value, **kwargs): self.outputs.append(("success", value))
    def expander(self, *args, **kwargs): return _Context()
    def button(self, label, **kwargs):
        self.buttons[label] = kwargs
        return label in self.clicks
    def selectbox(self, label, options, **kwargs):
        key = kwargs.get("key")
        self.selectboxes[key] = list(options)
        value = self.selected.get(key)
        return value if value in options else None
    def text_input(self, label, **kwargs): return self.selected.get(kwargs.get("key"), "")
    def checkbox(self, label, **kwargs):
        key = kwargs.get("key")
        if key not in self.session_state and key in self.checkbox_values:
            self.session_state[key] = self.checkbox_values[key]
        return bool(self.session_state.get(key, False))
    def progress(self, value, **kwargs): return SimpleNamespace(progress=lambda *args, **kwargs: None)
    def rerun(self): self.reruns += 1


class Handoff2ORoutingTests(unittest.TestCase):
    def _active_demo_state(self):
        session = new_session("demonstration", list(load_practice_invoices()), workflow_id="agent-assisted")
        key = "timer-demonstration-practice-001"
        state = {
            "workflow_sessions": {"demonstration:demonstration:agent-assisted": session},
            "active_timer_key": key,
            key: {"started": time.monotonic() - 2, "last": time.monotonic() - 1, "active": 1.0, "elapsed": 1.0, "paused": False},
        }
        return state, session, key

    def test_top_level_demo_rerun_runs_real_demonstration_route_without_pausing(self):
        state, session, key = self._active_demo_state()
        fake = RoutingStreamlit("Demonstration", state)
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1", "SWE_DEMONSTRATION_ONLY": "0"}), patch.object(app, "_st", return_value=fake), patch.object(app, "_render_ollama_readiness"), patch.object(app, "_render_source"), patch.object(app, "_render_business_rules"), patch.object(app, "_output_editor", return_value=(None, None)):
            app.main()
        self.assertFalse(state[key]["paused"])
        session = state["workflow_sessions"]["demonstration:demonstration:agent-assisted"]
        self.assertEqual(session.review_intervals["practice-001"][0]["status"], "active")

    def test_top_level_workspace_navigation_pauses_and_checkpoints_demo_interval(self):
        state, session, key = self._active_demo_state()
        fake = RoutingStreamlit("Results", state)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(app, "_st", return_value=fake), patch.object(app, "_render_ollama_readiness"), patch.object(app, "_results"), patch.object(app, "_store", return_value=WorkbenchStore(directory)):
                app.main()
            self.assertTrue(state[key]["paused"])
            session = state["workflow_sessions"]["demonstration:demonstration:agent-assisted"]
            self.assertEqual(session.review_intervals["practice-001"][0]["status"], "paused")
            restored = WorkbenchStore(directory).load(session.session_id)
            self.assertEqual(restored.review_intervals["practice-001"][0]["status"], "paused")

    def test_unstarted_timer_does_not_block_model_management(self):
        state = {"active_timer_key": "timer-practice-n-manual-practice-001", "timer-practice-n-manual-practice-001": {"started": None, "paused": False}}
        fake = SimpleNamespace(session_state=state)
        ready = SimpleNamespace(status="available")
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "0", "SWE_WORKBENCH_DIR": directory}):
            self.assertIsNone(app._model_mutation_block(fake, "http://localhost:11434", ready))

    def test_persisted_unfinished_case_is_identified_without_modifying_session(self):
        state = {}
        fake = SimpleNamespace(session_state=state)
        with tempfile.TemporaryDirectory() as directory:
            session = new_session("practice", ["practice-001"], workflow_id="manual")
            session.checkpoint_review_interval("timer-practice-x-manual-practice-001", "practice-001", "interrupted", "45", "2026-12-26T11:00:00Z", "80")
            store = WorkbenchStore(directory)
            store.save(session)
            before = (Path(directory) / f"{session.session_id}.json").read_bytes()
            with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "0", "SWE_WORKBENCH_DIR": directory}):
                reason = app._model_mutation_block(fake, "http://localhost:11434", SimpleNamespace(status="available"))
            self.assertIn(session.session_id, reason)
            self.assertIn("practice-001", reason)
            self.assertEqual(before, (Path(directory) / f"{session.session_id}.json").read_bytes())


class Handoff2OModelManagerTests(unittest.TestCase):
    def test_endpoint_normalization_blocks_alias_bypass_and_restored_endpoint(self):
        coordinator = OllamaOperationCoordinator()
        self.assertEqual(normalize_endpoint("http://localhost:11434/"), normalize_endpoint("http://127.0.0.1:11434"))
        restored_session_endpoint = "http://localhost:11434"
        configured_manager_endpoint = "http://127.0.0.1:11434/"
        with coordinator.inference(restored_session_endpoint):
            with self.assertRaises(OllamaOperationBusy):
                with coordinator.management(configured_manager_endpoint):
                    pass
        with coordinator.management(configured_manager_endpoint):
            with self.assertRaises(OllamaOperationBusy):
                with coordinator.inference(restored_session_endpoint):
                    pass
            with self.assertRaises(OllamaOperationBusy):
                with coordinator.management("http://localhost:11434"):
                    pass

    def test_versioned_offline_catalog_and_exact_installed_filtering(self):
        catalog = available_model_catalog()
        self.assertTrue(MODEL_CATALOG_VERSION)
        self.assertEqual(MODEL_CATALOG_SOURCE, "https://ollama.com/library")
        identifiers = {item.identifier for item in catalog}
        self.assertIn("gemma3:4b", identifiers)
        self.assertIn("deepseek-r1:7b", identifiers)
        self.assertEqual({"Lightweight", "General purpose", "Higher parameter count", "Reasoning oriented"}, {item.category for item in catalog})
        remaining = app._available_catalog_models(catalog, {"gemma3:4b"})
        self.assertNotIn("gemma3:4b", {item.identifier for item in remaining})
        self.assertTrue(any(item.identifier == "gemma3:1b" for item in remaining))
        self.assertTrue(all(item.estimated_download_gb is None or float(item.estimated_download_gb) > 0 for item in catalog))

    def test_install_and_removal_confirmation_reset_when_identifier_changes(self):
        state = {}
        self.assertFalse(app._reset_scoped_confirmation(state, "install-confirm", "gemma3:4b"))
        state["install-confirm"] = True
        self.assertTrue(app._reset_scoped_confirmation(state, "install-confirm", "gemma3:4b"))
        self.assertFalse(app._reset_scoped_confirmation(state, "install-confirm", "gemma3:12b"))
        state["install-confirm"] = True
        state["install-confirm-revoke"] = True
        self.assertFalse(app._reset_scoped_confirmation(state, "install-confirm", "gemma3:12b"))
        self.assertFalse(app._reset_scoped_confirmation(state, "remove-confirm", "model:a"))
        state["remove-confirm"] = True
        self.assertFalse(app._reset_scoped_confirmation(state, "remove-confirm", "model:b"))

    def test_model_manager_distinguishes_inventory_failure_and_unexpected_readiness_error(self):
        state = {}
        fake = ManagerStreamlit(state=state)
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available", model_count=1, version="v")), patch.object(app, "list_managed_models", side_effect=RuntimeError("inventory offline")), patch.object(app, "_model_mutation_block", return_value="inventory blocked"):
            app._render_model_manager(fake)
        messages = " ".join(str(value) for _kind, value in fake.outputs)
        self.assertIn("Installed-model inventory is unavailable", messages)
        self.assertNotIn("No models are installed", messages)
        self.assertNotIn("gemma3:4b", fake.selectboxes["manager-install-selection"])
        self.assertTrue(fake.buttons["Install selected model"]["disabled"])

        broken = ManagerStreamlit()
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", side_effect=RuntimeError("unexpected")), patch.object(app, "_model_mutation_block", return_value="readiness blocked"):
            app._render_model_manager(broken)
        self.assertTrue(any(kind == "error" and "readiness could not be determined" in value for kind, value in broken.outputs))

    def test_model_manager_catalog_failure_retains_custom_identifier_option(self):
        fake = ManagerStreamlit()
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available_no_models", model_count=0, version="v")), patch.object(app, "list_managed_models", return_value=[]), patch.object(app, "available_model_catalog", side_effect=RuntimeError("catalog unavailable")), patch.object(app, "_model_mutation_block", return_value="blocked"):
            app._render_model_manager(fake)
        self.assertEqual(fake.selectboxes["manager-install-selection"], ["__custom_model_identifier__"])
        self.assertTrue(any(kind == "warning" and "custom model identifier" in value for kind, value in fake.outputs))

    def test_install_success_is_confirmed_and_feedback_survives_rerun(self):
        selected = {"manager-install-selection": "gemma3:4b"}
        state = {"manager-install-consent-target": "gemma3:4b", "manager-install-consent": True}
        fake = ManagerStreamlit(state=state, selected=selected, clicks={"Install selected model"})
        installed = ManagedModel("gemma3:4b", "digest", 3_400_000_000, "4B", "4.3B", "Q4_K_M", "gemma3", "gemma3", 131072)
        list_results = [[], [], [installed]]
        client = SimpleNamespace(pull_model=lambda name, callback: callback({"status": "success", "total": 4, "completed": 4}), delete_model=lambda name: None)
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available_no_models", model_count=0, version="v")), patch.object(app, "check_ollama_readiness", return_value=SimpleNamespace(status="available_no_models")), patch.object(app, "list_managed_models", side_effect=lambda *_args, **_kwargs: list_results.pop(0)), patch.object(app, "OllamaClient", return_value=client), patch.object(app, "_model_mutation_block", return_value=None):
            app._render_model_manager(fake)
        self.assertEqual(state["manager-operation-notice"][0], "success")
        self.assertIn("gemma3:4b", state["manager-operation-notice"][1])
        self.assertTrue(state["manager-install-consent-revoke"])
        fake.selected["manager-install-selection"] = None
        fake.clicks.clear()
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available", model_count=1, version="v")), patch.object(app, "list_managed_models", return_value=[installed]), patch.object(app, "_model_mutation_block", return_value=None):
            app._render_model_manager(fake)
        self.assertTrue(any(kind == "success" and "Installed gemma3:4b" in value for kind, value in fake.outputs))
        self.assertNotIn("gemma3:4b", fake.selectboxes["manager-install-selection"])

    def test_failed_download_feedback_survives_rerun_and_revokes_consent(self):
        selected = {"manager-install-selection": "gemma3:4b"}
        state = {"manager-install-consent-target": "gemma3:4b", "manager-install-consent": True}
        fake = ManagerStreamlit(state=state, selected=selected, clicks={"Install selected model"})
        client = SimpleNamespace(pull_model=lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("download interrupted")), delete_model=lambda *_: None)
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available_no_models", model_count=0, version="v")), patch.object(app, "check_ollama_readiness", return_value=SimpleNamespace(status="available_no_models")), patch.object(app, "list_managed_models", return_value=[]), patch.object(app, "OllamaClient", return_value=client), patch.object(app, "_model_mutation_block", return_value=None):
            app._render_model_manager(fake)
        self.assertEqual(state["manager-operation-notice"][0], "error")
        self.assertIn("interrupted", state["manager-operation-notice"][1])
        self.assertTrue(state["manager-install-consent-revoke"])
        fake.clicks.clear()
        fake.selected["manager-install-selection"] = None
        with patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available_no_models", model_count=0, version="v")), patch.object(app, "list_managed_models", return_value=[]), patch.object(app, "_model_mutation_block", return_value=None):
            app._render_model_manager(fake)
        self.assertTrue(any(kind == "error" and "download interrupted" in value for kind, value in fake.outputs))

    def test_removal_requires_selected_consent_and_preserves_historical_file(self):
        installed = ManagedModel("gemma3:4b", "digest", 3_400_000_000, "4B", "4.3B", "Q4_K_M", "gemma3", "gemma3", 131072)
        selected = {"manager-remove-model": "gemma3:4b"}
        state = {"manager-remove-consent-target": "gemma3:4b", "manager-remove-consent": True}
        fake = ManagerStreamlit(state=state, selected=selected, clicks={"Remove selected model"})
        client = SimpleNamespace(pull_model=lambda *_: None, delete_model=lambda name: self.assertEqual(name, "gemma3:4b"))
        list_results = [[installed], [installed], []]
        with tempfile.TemporaryDirectory() as directory:
            session = new_session("practice", ["practice-001"], workflow_id="manual")
            store = WorkbenchStore(directory)
            store.save(session)
            record = Path(directory) / f"{session.session_id}.json"
            before = record.read_bytes()
            with patch.object(app, "_store", return_value=store), patch.object(app, "_ollama_endpoint", return_value="http://localhost:11434"), patch.object(app, "_readiness", return_value=SimpleNamespace(status="available", model_count=1, version="v")), patch.object(app, "check_ollama_readiness", return_value=SimpleNamespace(status="available")), patch.object(app, "list_managed_models", side_effect=lambda *_args, **_kwargs: list_results.pop(0)), patch.object(app, "OllamaClient", return_value=client), patch.object(app, "_model_mutation_block", return_value=None):
                app._render_model_manager(fake)
            self.assertEqual(record.read_bytes(), before)
        self.assertIn("success", state["manager-operation-notice"][0])


if __name__ == "__main__":
    unittest.main()
