"""Application-level tests for the Streamlit workbench without requiring a server."""

import json
import sys
from dataclasses import replace
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from synthetic_work_economics.experiments.invoice_processing import load_practice_invoices


class _Context:
    def __init__(self, metrics=None, owner=None): self.metrics = metrics if metrics is not None else []; self.owner = owner
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def metric(self, *args, **kwargs): self.metrics.append((args, kwargs))
    def markdown(self, *args, **kwargs): pass
    def write(self, *args, **kwargs):
        if self.owner is not None: self.owner.write(*args, **kwargs)
    def number_input(self, label, value=0, **kwargs): return value
    def selectbox(self, label, values, **kwargs): return values[kwargs.get("index", 0)]


class FakeStreamlit:
    def __init__(self, *, disposition=None, submit=False, preview=False, reason=None, secondary=None, session_state=None, widget_values=None, click_labels=None, radio_values=None, selectbox_values=None):
        self.disposition = disposition
        self.submit = submit
        self.preview = preview
        self.reason = reason
        self.secondary = secondary
        self.labels = []
        self.session_state = session_state if session_state is not None else {}
        self.widget_values = widget_values or {}
        self.click_labels = set(click_labels or ())
        self.radio_values = radio_values or {}
        self.selectbox_values = selectbox_values or {}
        self.dataframes = []
        self.writes = []
        self.button_calls = []
        self.radio_calls = []
        self.messages = []
        self.captions = []
        self.text_input_defaults = []
        self.metrics = []
        self.charts = []
        self.downloads = []
        self.rerun_count = 0
        self.column_sizes = []

    def subheader(self, *args, **kwargs): pass
    def metric(self, *args, **kwargs): self.metrics.append((args, kwargs))
    def markdown(self, *args, **kwargs): pass
    def caption(self, *args, **kwargs): self.captions.append(args[0] if args else "")
    def write(self, *args, **kwargs): self.writes.append(args)
    def table(self, *args, **kwargs): pass
    def dataframe(self, *args, **kwargs): self.dataframes.append(args)
    def bar_chart(self, *args, **kwargs): self.charts.append((args, kwargs))
    def altair_chart(self, *args, **kwargs): self.charts.append((args, kwargs))
    def json(self, *args, **kwargs): pass
    def columns(self, count, **kwargs):
        size = count if isinstance(count, int) else len(count)
        self.column_sizes.append(size)
        return [_Context(self.metrics, self) for _ in range(size)]
    def expander(self, label, **kwargs):
        self.labels.append(label)
        return _Context(self.metrics, self)
    def text_input(self, label, value="", **kwargs):
        self.labels.append(label)
        self.text_input_defaults.append((label, value))
        return self.widget_values.get(kwargs.get("key"), value)
    def number_input(self, label, value=0, **kwargs):
        self.labels.append(label)
        return value
    def select_slider(self, label, *, options, value, **kwargs):
        self.labels.append(label)
        return value
    def selectbox(self, label, values, **kwargs):
        self.labels.append(label)
        return values[kwargs.get("index", 0)]
    def warning(self, *args, **kwargs): self.messages.append(("warning", args))
    def button(self, label, **kwargs):
        self.button_calls.append(label)
        return self.submit if label == "Submit disposition" else self.preview if label == "Check entered values" else label in self.click_labels
    def radio(self, *args, **kwargs):
        self.radio_calls.append((args, kwargs))
        return self.radio_values.get(kwargs.get("key"), self.radio_values.get(args[0], self.disposition))
    def selectbox(self, label, values, **kwargs):
        self.labels.append(label)
        key = kwargs.get("key")
        selected = self.selectbox_values.get(key, self.selectbox_values.get(label))
        if selected is not None and selected in values:
            return selected
        return self.reason if self.reason is not None else values[kwargs.get("index", 0)]
    def multiselect(self, label, values, **kwargs): return [value for value in self.secondary if value in values] if self.secondary is not None else kwargs.get("default", [])
    def error(self, *args, **kwargs): self.messages.append(("error", args))
    def info(self, *args, **kwargs): self.messages.append(("info", args))
    def success(self, *args, **kwargs): self.messages.append(("success", args))
    def spinner(self, *args, **kwargs): return _Context()
    def download_button(self, *args, **kwargs): self.downloads.append((args, kwargs)); return False
    def rerun(self): self.rerun_count += 1


class WorkbenchApplicationTests(unittest.TestCase):
    def test_default_workbench_storage_is_isolated_from_parent_project(self):
        expected = Path("/isolated-home/.synthetic-work-economics-lab/workbench")
        with patch.dict("os.environ", {}, clear=True), patch("app.Path.home", return_value=Path("/isolated-home")), patch("app.WorkbenchStore") as store_type:
            app._store()
            store_type.assert_called_once_with(str(expected))

    def test_evaluation_run_classification_keeps_development_and_formal_records_distinct(self):
        self.assertEqual(app._evaluation_run_classification("development_fixture"), "Development fixture / rehearsal (not a formal evaluation)")
        self.assertEqual(app._evaluation_run_classification("formal_evaluation"), "Formal evaluation lifecycle record")
        self.assertEqual(app._evaluation_run_classification("unexpected"), "Unrecognized lifecycle record")

    def _submit_after_check(self, invoice, workflow_id, *, prefix, initial=None, disposition="Accept", reason=None, secondary=None, reviewer_notes="", widget_values=None):
        state = {}
        defaults = {
            f"{prefix}-supplier": invoice.supplier.get("name") or "",
            f"{prefix}-id": invoice.invoice_id or "",
            f"{prefix}-date": invoice.invoice_date or "",
            f"{prefix}-due-date": invoice.due_date or "",
            f"{prefix}-currency": invoice.currency or "",
            f"{prefix}-subtotal": str(invoice.subtotal) if invoice.subtotal is not None else "",
            f"{prefix}-tax": str(invoice.tax) if invoice.tax is not None else "",
            f"{prefix}-total": str(invoice.total) if invoice.total is not None else "",
            f"{prefix}-po": invoice.purchase_order_id or "",
        }
        for index, line in enumerate(invoice.line_items):
            for suffix, value in (("desc", line.description), ("item", line.item_id), ("qty", line.quantity), ("price", line.unit_price), ("amount", line.amount), ("ordered", line.ordered_quantity), ("shipped", line.shipment_quantity)):
                defaults[f"{prefix}-{suffix}-{index}"] = "" if value is None else str(value)
        defaults.update(widget_values or {})
        widget_values = defaults
        idle = FakeStreamlit(session_state=state, widget_values=widget_values)
        app._output_editor(idle, invoice, workflow_id, initial=initial, attention_fields=set(initial.fields) if initial else None, key_prefix=prefix)
        self.assertFalse(idle.radio_calls, "disposition controls must not appear before verification")
        checked = FakeStreamlit(preview=True, session_state=state, widget_values=widget_values)
        output, action = app._output_editor(checked, invoice, workflow_id, initial=initial, attention_fields=set(initial.fields) if initial else None, key_prefix=prefix)
        self.assertIsNone(output)
        self.assertEqual(checked.radio_calls[0][1]["index"], None, "neither disposition may be preselected")
        self.assertIn("No disposition is selected. Choose Accept or Escalate before submitting.", checked.captions)
        submitted = FakeStreamlit(disposition=disposition, submit=True, reason=reason, secondary=secondary, session_state=state, widget_values=widget_values)
        output, action = app._output_editor(submitted, invoice, workflow_id, initial=initial, attention_fields=set(initial.fields) if initial else None, key_prefix=prefix)
        self.assertIn(f"Selected disposition: {disposition}. You can change it before submitting.", submitted.captions)
        return output, action, submitted, state

    def test_all_authored_practice_invoices_render_contract_fields(self):
        invoices = load_practice_invoices()
        self.assertEqual(len(invoices), 4)
        for invoice in invoices.values():
            fake = FakeStreamlit()
            app._render_source(fake, invoice)
            self.assertIn("Supporting documents", fake.labels)
            self.assertIn((f"Purchase order: {invoice.purchase_order_id if invoice.purchase_order_id is not None else 'Not provided'}",), fake.writes)
            self.assertEqual(len(fake.dataframes), 2)
            self.assertIn("Description", fake.dataframes[1][0][0])

    def test_completed_record_keeps_intentional_null_correction_distinct(self):
        from synthetic_work_economics.experiments.invoice_processing import FieldClassification, FieldState, WorkflowOutput
        output = WorkflowOutput("practice-001", "manual", {"due_date": FieldState(FieldClassification.CONDITIONALLY_REQUIRED, reviewer_modified=None, reviewer_modified_set=True)}, (), (), "Accept")
        self.assertEqual(app._completed_field_text(output, "due_date"), "Explicitly cleared by reviewer")
        self.assertEqual(app._completed_field_text(output, "invoice_id"), "Not provided")

    def test_completed_demonstration_route_renders_post_submission_score(self):
        from synthetic_work_economics.experiments.invoice_processing import DecisionRecord, contract_to_dict, validate_workflow_output, ground_workflow_output, now_utc, new_session
        invoice = load_practice_invoices()["practice-001"]
        output = app._demo_output(invoice)
        validation, _ = validate_workflow_output(invoice, output)
        grounding = ground_workflow_output(invoice, output)
        session = new_session("demonstration", list(load_practice_invoices()), workflow_id="agent-assisted")
        payload = {
            "source_invoice": contract_to_dict(invoice),
            "output": contract_to_dict(output),
            "initial_output": contract_to_dict(output),
            "reviewed_output": contract_to_dict(output),
            "initial_validation": contract_to_dict(validation),
            "final_validation": contract_to_dict(validation),
            "initial_grounding": contract_to_dict(grounding),
            "final_grounding": contract_to_dict(grounding),
            "events": [], "execution_records": [],
        }
        session.record_decision(DecisionRecord(invoice.case_id, "agent-assisted", output.decision.value, now_utc(), payload))
        fake = FakeStreamlit(session_state={"workflow_sessions": {"demonstration:demonstration:agent-assisted": session}})
        app._demonstration_case(fake, invoice)
        self.assertIn("Practice after-action review", fake.labels)
        self.assertIn("Reference-scored outcome: correctly_accepted", " ".join(str(item) for item in fake.writes))

    def test_start_new_practice_session_creates_fresh_workflow_state(self):
        fake = FakeStreamlit()
        fake.session_state = {
            "practice_session_nonce": "oldnonce",
            "workflow_sessions": {"practice:oldnonce:agent-assisted": object()},
            "research_settings": {"ollama_timeout_seconds": 180},
        }
        nonce = app._start_new_practice_session(fake)
        self.assertNotEqual(nonce, "oldnonce")
        self.assertIn(f"practice:{nonce}:manual", fake.session_state["workflow_sessions"])
        self.assertIn(f"practice:{nonce}:agent-assisted", fake.session_state["workflow_sessions"])
        fresh = fake.session_state["workflow_sessions"][f"practice:{nonce}:agent-assisted"]
        self.assertEqual(fresh.completed, {})
        self.assertEqual(fresh.execution_attempts, {})

    def test_session_label_and_duration_are_compact_and_readable(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session
        session = new_session("practice", ["practice-001"], workflow_id="agent-assisted")
        self.assertIn("Agent Assisted", app._session_label(session))
        self.assertIn("0/1", app._session_label(session))
        self.assertNotIn(session.session_id, app._session_label(session))
        self.assertEqual(app._format_duration(Decimal("800")), "800 ms")
        self.assertEqual(app._format_duration(Decimal("1500")), "1.5 s")
        self.assertEqual(app._format_duration(Decimal("121123")), "2 min 1.1 s")

    def test_unsupported_model_tags_remain_unpriced_and_custom_rates_are_explicit(self):
        from synthetic_work_economics.models import ModelIdentity
        from synthetic_work_economics.experiments.invoice_processing import illustrative_profile
        self.assertIsNone(illustrative_profile(ModelIdentity("ollama", "qwen2.5:14b")))
        self.assertIsNone(illustrative_profile(ModelIdentity("ollama", "gemma2:9b")))
        known = illustrative_profile(ModelIdentity("ollama", "qwen2.5:7b-instruct-q4_K_M"))
        self.assertEqual(known.rate_source, "preset")
        custom = illustrative_profile(ModelIdentity("ollama", "gemma2:9b"), custom=(Decimal("0.7"), Decimal("1.1")))
        self.assertEqual(custom.rate_source, "user-defined")
        self.assertEqual(custom.input_rate_per_million_tokens, Decimal("0.7"))

    def test_results_empty_session_shows_progress_without_inventing_outcomes(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        fake = FakeStreamlit(session_state={"workflow_sessions": {"manual-empty": session}})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}):
            app._results(fake)
        self.assertTrue(fake.dataframes)
        pending_rows = next(args[0] for args in fake.dataframes if args[0] and "Case" in args[0][0] and "State" in args[0][0])
        self.assertEqual(len(pending_rows), 4)
        self.assertEqual(pending_rows[0]["State"], "Not Started")
        self.assertEqual(pending_rows[0]["Cost status"], "No recorded expenditure")
        self.assertTrue(fake.charts)
        self.assertEqual(fake.charts[-1][0][0]["Cases"], [0, 0, 0, 0, 0])
        self.assertTrue(any(args[0] == "Unfinished cases" and args[1] == len(session.case_ids) for args, _ in fake.metrics))

    def test_streamlit_application_modes_render_without_exceptions(self):
        import os
        from tempfile import TemporaryDirectory
        from streamlit.testing.v1 import AppTest
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, patch.dict(os.environ, {"SWE_WORKBENCH_DIR": workbench, "SWE_PUBLIC_MODE": "1", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
            rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
            self.assertFalse(list(rendered.exception))
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Overview")
            self.assertEqual(rendered.radio(key="workspace-mode").options, ["Overview", "Economics Calculator", "Demonstration", "Practice", "Evaluation (locked)", "Results"])
            self.assertTrue(any("Dependable work is the unit of measurement." in item.value for item in rendered.subheader))
            overview_markdown = "\n".join(item.value for item in rendered.markdown)
            overview_text = overview_markdown + "\n" + "\n".join(item.value for item in rendered.info)
            self.assertIn("no prior familiarity is required", overview_text)
            self.assertIn("bounded execution, deterministic verification, source grounding, preserved evidence, and human decision authority", overview_text)
            self.assertIn("Picture It: Four Golden Girls, One Checkbook", overview_markdown)
            self.assertIn("https://www.linkedin.com/pulse/picture-four-golden-girls-one-checkbook-bryan-hill-3aiae/", overview_markdown)
            self.assertNotIn("workflow_sessions", rendered.session_state)
            self.assertFalse(any("Open Model Manager" == button.label for button in rendered.button))
            self.assertFalse(list(rendered.warning), "Overview must not probe Ollama or require a local service")
            rendered.button(key="overview-open-economics-calculator").click().run()
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Economics Calculator")
            rendered.run()
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Economics Calculator", "ordinary reruns must retain the selected workspace")
            rendered.radio(key="workspace-mode").set_value("Overview").run()
            rendered.button(key="overview-open-demonstration").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertFalse(list(rendered.warning), "prerecorded demonstration must remain usable without Ollama")
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Demonstration")
            self.assertTrue(any(button.label == "Begin review" for button in rendered.button))
            rendered.button(key="timer-demonstration-practice-001-begin").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(button.label == "Pause review" for button in rendered.button))
            rendered.button(key="timer-demonstration-practice-001-pause").click().run()
            self.assertTrue(any(button.label == "Resume review" for button in rendered.button))
            rendered.button(key="timer-demonstration-practice-001-resume").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(button.label == "Pause review" for button in rendered.button))
            rendered.radio(key="workspace-mode").set_value("Overview").run()
            self.assertTrue(rendered.session_state["timer-demonstration-practice-001"]["paused"])
            session = rendered.session_state["workflow_sessions"]["demonstration:demonstration:agent-assisted"]
            self.assertEqual(session.review_intervals["practice-001"][0]["status"], "paused")
            rendered.button(key="overview-open-demonstration").click().run()
            self.assertTrue(any(button.label == "Resume review" for button in rendered.button))
            rendered.radio(key="workspace-mode").set_value("Practice").run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(button.label == "Start a new practice session" for button in rendered.button))
            rendered.radio(key="workspace-mode").set_value("Overview").run()
            rendered.button(key="overview-open-evaluation-locked").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertEqual(rendered.radio(key="workspace-mode").value, "Evaluation (locked)")
            self.assertTrue(any("unavailable in public" in item.value for item in rendered.warning))
            self.assertFalse(any("24 unique synthetic cases" in str(metric.value) for metric in rendered.metric))
            self.assertFalse(any(button.label == "Create preparation record" for button in rendered.button))
            rendered.radio(key="workspace-mode").set_value("Overview").run()
            rendered.button(key="overview-open-results").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any("Results" in item.value for item in rendered.subheader))

    def test_evaluation_workspace_creates_only_a_local_preparation_record(self):
        import os
        from streamlit.testing.v1 import AppTest
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, TemporaryDirectory() as evaluations, patch.dict(os.environ, {
            "SWE_WORKBENCH_DIR": workbench,
            "SWE_EVALUATION_DIR": evaluations,
            "SWE_PUBLIC_MODE": "0",
            "SWE_DEMONSTRATION_ONLY": "0",
            "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1",
        }, clear=False):
            rendered = AppTest.from_file(str(app_path), default_timeout=20).run()
            rendered.button(key="overview-open-evaluation-locked").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any(button.label == "Create preparation record" for button in rendered.button))
            rendered.button(key="evaluation-create-preparation").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertTrue(any("Researcher decisions still required" in item.value for item in rendered.markdown))
            self.assertEqual(len(rendered.dataframe[0].value), 13)
            self.assertTrue(all(value == "Pending" for value in rendered.dataframe[0].value["Status"]))
            store = app.EvaluationStore(evaluations)
            records = store.list_runs()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].stage, app.LifecycleStage.PREPARATION.value)
            self.assertEqual(records[0].run_kind, "formal_evaluation")
            self.assertFalse(records[0].assignments)
            self.assertIsNone(records[0].protected_artifacts)

    def test_evaluation_workspace_can_start_isolated_development_fixture_run(self):
        import os
        from streamlit.testing.v1 import AppTest
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        with TemporaryDirectory() as workbench, TemporaryDirectory() as evaluations, patch.dict(os.environ, {
            "SWE_WORKBENCH_DIR": workbench, "SWE_EVALUATION_DIR": evaluations,
            "SWE_PUBLIC_MODE": "0", "SWE_DEMONSTRATION_ONLY": "0",
            "SWE_ENABLE_DEVELOPMENT_FIXTURE_UI": "1", "SWE_EVALUATION_MOCK_PROVIDER": "1",
            "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1",
        }, clear=False):
            rendered = AppTest.from_file(str(app_path), default_timeout=30).run()
            rendered.button(key="overview-open-evaluation-locked").click().run()
            rendered.button(key="evaluation-start-development-rehearsal").click().run()
            self.assertFalse(list(rendered.exception))
            records = app.EvaluationStore(evaluations).list_runs()
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].run_kind, "development_fixture")
            self.assertEqual(records[0].stage, app.LifecycleStage.EXECUTING.value)
            self.assertEqual(len(records[0].assignments), 24)
            self.assertTrue(any("automated approval-shaped test records" in item.value for item in rendered.info))
            decisions = next(table.value for table in rendered.dataframe if "Decision" in table.value.columns)
            self.assertTrue(all(value == "Development fixture only" for value in decisions["Status"]))
            self.assertNotIn("discrepancy_signals", str(rendered))
            self.assertTrue(any("Next frozen assignment" in item.value for item in rendered.markdown))
            self.assertTrue(any("Development fixture / rehearsal (not a formal evaluation)" in item.value for item in rendered.markdown))
            self.assertIn("Lifecycle stage", str(rendered))
            self.assertIn("Controlled Execution", str(rendered))
            self.assertTrue(any("Begin next assigned invoice" == item.label for item in rendered.button))
            rendered.text_input(key="evaluation-reviewer-identity").set_value("Development reviewer").run()
            next_button = next(item for item in rendered.button if item.label == "Begin next assigned invoice")
            next_button.click().run()
            self.assertFalse(list(rendered.exception))
            self.assertFalse(any(item.value == "Source invoice" for item in rendered.subheader), "source display follows the explicit timing start")
            active = app.EvaluationStore(evaluations).load(records[0].run_id)
            material = app.EvaluationStore(evaluations).reviewer_material(active)
            invoice = app.contract_from_dict("invoice_input", material["invoice"])
            if active.active_case["workflow_id"] == "manual":
                begin_review = next(item for item in rendered.button if item.label == "Begin assigned review")
                begin_review.click().run()
                self.assertFalse(list(rendered.exception))
                self.assertTrue(any(item.value == "Source invoice" for item in rendered.subheader))
                self.assertTrue(any("Check entered values" == item.label for item in rendered.button))
                self.assertFalse(any("Submit disposition" == item.label for item in rendered.button), "disposition remains hidden until deterministic checks are reviewed")
                prefix = f"evaluation-{records[0].run_id}-{invoice.case_id}-manual"
                line = invoice.line_items[0]
                entered = {
                    f"{prefix}-supplier": invoice.supplier["name"], f"{prefix}-id": invoice.invoice_id,
                    f"{prefix}-date": invoice.invoice_date, f"{prefix}-due-date": invoice.due_date or "",
                    f"{prefix}-currency": invoice.currency or "", f"{prefix}-desc-0": line.description or "",
                    f"{prefix}-item-0": line.item_id or "", f"{prefix}-qty-0": str(line.quantity or ""),
                    f"{prefix}-price-0": str(line.unit_price or ""), f"{prefix}-amount-0": str(line.amount or ""),
                    f"{prefix}-ordered-0": str(line.ordered_quantity or ""), f"{prefix}-shipped-0": str(line.shipment_quantity or ""),
                    f"{prefix}-subtotal": str(invoice.subtotal or ""), f"{prefix}-tax": str(invoice.tax or ""),
                    f"{prefix}-total": str(invoice.total or ""), f"{prefix}-po": invoice.purchase_order_id or "",
                }
                for key, value in entered.items():
                    rendered.text_input(key=key).set_value(value)
                rendered.button(key=f"{prefix}-preview").click().run()
                table_columns = [set(table.value.columns) for table in rendered.dataframe]
                self.assertTrue(any({"Field", "Status", "Source value", "Workflow value", "Explanation"} <= columns for columns in table_columns))
                self.assertTrue(any({"Verification check", "Status", "Explanation"} <= columns for columns in table_columns))
                self.assertTrue(any("Submit disposition" == item.label for item in rendered.button))
                self.assertIsNone(rendered.radio(key=f"{prefix}-disposition").value)
                self.assertTrue(any("No disposition is selected" in item.value for item in rendered.caption))
                rendered.radio(key=f"{prefix}-disposition").set_value("Accept").run()
                self.assertTrue(any("Selected disposition: Accept" in item.value for item in rendered.caption))
                rendered.radio(key=f"{prefix}-disposition").set_value("Escalate").run()
                rendered.session_state[f"{prefix}-reason"] = "MISSING_REQUIRED_FIELD"
                rendered.run()
                rendered.button(key=f"{prefix}-submit").click().run()
            else:
                model_input = rendered.selectbox(key=f"evaluation-mock-model-{records[0].run_id}-{invoice.case_id}")
                model_input.set_value(model_input.options[1]).run()
                rendered.button(key=f"evaluation-run-agent-{records[0].run_id}-{invoice.case_id}").click().run()
                self.assertFalse(list(rendered.exception))
                self.assertTrue(any("Provisional model output" in item.value for item in rendered.markdown))
                prefix = f"evaluation-{records[0].run_id}-{invoice.case_id}-agent-review"
                rendered.button(key=f"{prefix}-preview").click().run()
                rendered.radio(key=f"{prefix}-disposition").set_value("Escalate")
                reason_input = rendered.selectbox(key=f"{prefix}-reason")
                if reason_input.options:
                    reason_input.set_value(reason_input.options[1]).run()
                rendered.button(key=f"{prefix}-submit").click().run()
            self.assertFalse(list(rendered.exception))
            persisted = app.EvaluationStore(evaluations).load(records[0].run_id)
            self.assertIn(invoice.case_id, persisted.terminal_cases, [item.value for item in rendered.error])
            self.assertEqual(rendered.session_state["evaluation-reviewer-identity"], "Development reviewer")
            self.assertEqual(persisted.terminal_cases[invoice.case_id]["terminal_status"], "completed")
            self.assertTrue(persisted.terminal_cases[invoice.case_id]["locked"])
            following = persisted._next_assignment()
            self.assertIsNotNone(following)
            rendered.button(key=f"evaluation-begin-case-{records[0].run_id}-{following['case_id']}").click().run()
            self.assertFalse(list(rendered.exception))
            self.assertEqual(rendered.text_input(key="evaluation-reviewer-identity").value, "Development reviewer")

    def test_persisted_manual_completion_renders_locked_view_before_timer_or_editor(self):
        from tempfile import TemporaryDirectory
        from synthetic_work_economics.experiments.invoice_processing import DecisionRecord, WorkbenchStore, new_session, now_utc
        invoice = load_practice_invoices()["practice-001"]
        with TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
            session.record_decision(DecisionRecord(invoice.case_id, "manual", "Escalate", now_utc(), {"output": {"saved": True}}))
            store.save(session)
            fake = FakeStreamlit(session_state={"practice_session_nonce": "restored"})
            with patch.object(app, "_public_mode", return_value=False), patch.object(app, "_store", return_value=store):
                app._manual_case(fake, invoice)
            self.assertTrue(any("Completed" in str(args) for kind, args in fake.messages if kind == "success"))
            self.assertFalse(fake.button_calls, "completed cases must not start or advance a timer")
            self.assertIn("Technical evidence and original saved record", fake.labels)
            self.assertEqual(fake.session_state["workflow_sessions"]["practice:restored:manual"].completed[invoice.case_id].decision, "Escalate")

    def test_failed_persistence_does_not_commit_or_mark_manual_case_complete(self):
        from unittest.mock import Mock
        from synthetic_work_economics.experiments.invoice_processing import ManualWorkflow, evaluate_invoice, output_from_evaluation, new_session
        invoice = load_practice_invoices()["practice-001"]
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        fake = FakeStreamlit(session_state={"practice_session_nonce": "save-failure", "workflow_sessions": {"practice:save-failure:manual": session}, "active_timer_key": "timer-practice-save-failure-manual-practice-001", "reviewer-draft": "keep me"})
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc="2026-12-25T00:00:00Z")
        failing_store = Mock()
        failing_store.save.side_effect = OSError("disk unavailable")
        with patch.object(app, "_public_mode", return_value=False), patch.object(app, "_store", return_value=failing_store):
            with self.assertRaisesRegex(OSError, "disk unavailable"):
                app._record_run(fake, invoice, run, "practice")
        self.assertNotIn(invoice.case_id, session.completed)
        self.assertNotIn("completed-practice-save-failure-manual-practice-001", fake.session_state)
        self.assertEqual(fake.session_state["reviewer-draft"], "keep me")
        self.assertEqual(fake.session_state["active_timer_key"], "timer-practice-save-failure-manual-practice-001")

    def test_duplicate_submission_cannot_replace_decision_or_duplicate_events(self):
        from synthetic_work_economics.experiments.invoice_processing import ManualWorkflow, evaluate_invoice, output_from_evaluation, new_session
        invoice = load_practice_invoices()["practice-001"]
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc="2026-12-25T00:00:00Z")
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        fake = FakeStreamlit(session_state={"practice_session_nonce": "dedupe", "workflow_sessions": {"practice:dedupe:manual": session}, "active_timer_key": None})
        with patch.object(app, "_public_mode", return_value=True):
            app._record_run(fake, invoice, run, "practice")
            original = session.completed[invoice.case_id]
            with self.assertRaisesRegex(ValueError, "already locked"):
                app._record_run(fake, invoice, run, "practice")
        self.assertIs(session.completed[invoice.case_id], original)
        self.assertEqual(len(session.completed), 1)
        self.assertEqual(session.completed[invoice.case_id].output["events"], original.output["events"])

    def test_practice_submission_queues_next_case_without_starting_its_timer(self):
        from synthetic_work_economics.experiments.invoice_processing import ManualWorkflow, evaluate_invoice, output_from_evaluation, new_session
        invoice = load_practice_invoices()["practice-001"]
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        fake = FakeStreamlit(session_state={"practice_session_nonce": "auto-next", "workflow_sessions": {"practice:auto-next:manual": session}, "active_timer_key": None})
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc="2026-12-27T00:00:00Z")
        with patch.object(app, "_public_mode", return_value=True):
            app._record_run(fake, invoice, run, "practice")
        next_case_id = session.next_case_id
        self.assertEqual(fake.session_state[f"practice-next-case:{session.session_id}:manual"], next_case_id)

        class RoutingFake(FakeStreamlit):
            def selectbox(self, label, values, **kwargs):
                self.labels.append(label)
                self.selected_case = self.session_state.get(kwargs.get("key"), values[kwargs.get("index", 0)])
                return self.selected_case
        routed = RoutingFake(session_state=fake.session_state, radio_values={"workflow-practice-auto-next": "Manual workflow"})
        with patch.object(app, "_manual_case") as manual_case, patch.object(app, "_pause_timer_for_navigation", return_value=True):
            app._practice_mode(routed, load_practice_invoices())
        select_key = "case-practice-auto-next-manual"
        self.assertEqual(routed.selected_case, next_case_id)
        self.assertEqual(routed.session_state[select_key], next_case_id)
        self.assertNotIn(f"timer-practice-auto-next-manual-{next_case_id}", routed.session_state)
        manual_case.assert_called_once_with(routed, load_practice_invoices()[next_case_id], "practice")

    def test_new_practice_session_does_not_reopen_or_overwrite_prior_manual_session(self):
        from synthetic_work_economics.experiments.invoice_processing import DecisionRecord, new_session, now_utc
        old = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        case_id = old.case_ids[0]
        old.record_decision(DecisionRecord(case_id, "manual", "Accept", now_utc(), {"saved": "old"}))
        fake = FakeStreamlit()
        fake.session_state = {"practice_session_nonce": "prior", "workflow_sessions": {"practice:prior:manual": old}, "research_settings": {}}
        new_nonce = app._start_new_practice_session(fake)
        self.assertIn(case_id, old.completed)
        self.assertEqual(old.completed[case_id].output, {"saved": "old"})
        self.assertEqual(fake.session_state["workflow_sessions"][f"practice:{new_nonce}:manual"].completed, {})

    def test_timer_records_active_review_and_isolated_workflow_keys(self):
        class TimerFake:
            def __init__(self): self.session_state = {}; self.calls = []; self.rerun_count = 0
            def button(self, label, **kwargs):
                self.calls.append(label)
                return label == "Begin review"
            def rerun(self): self.rerun_count += 1
        fake = TimerFake()
        with patch.object(app.time, "monotonic", side_effect=[0.0, 15.0]), patch.object(app, "_public_mode", return_value=True):
            self.assertIsNone(app._review_timer(fake, "timer-practice-session-manual-practice-001"))
            self.assertEqual(fake.rerun_count, 1)
            fake.calls.clear()
            effort, elapsed = app._review_timer(fake, "timer-practice-session-manual-practice-001")
        self.assertEqual(effort, Decimal("15000.00"))
        self.assertEqual(elapsed, Decimal("15000.00"))
        self.assertIn("timer-practice-session-manual-practice-001", fake.session_state)
        self.assertNotIn("timer-practice-session-agent-assisted-practice-001", fake.session_state)

    def test_paused_review_hides_work_and_resume_excludes_paused_gap(self):
        import tempfile
        from synthetic_work_economics.experiments.invoice_processing import new_session
        class TimerFake:
            def __init__(self):
                self.session_state = {"practice_session_nonce": "n", "workflow_sessions": {"practice:n:manual": new_session("practice", list(load_practice_invoices()), workflow_id="manual")}}
                self.click = "Begin review"
            def button(self, label, **kwargs): return label == self.click
            def info(self, *args, **kwargs): pass
            def error(self, *args, **kwargs): raise AssertionError(args)
            def rerun(self): pass
        fake = TimerFake()
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0"}), patch.object(app.time, "monotonic", side_effect=[0.0, 5.0, 100.0, 200.0, 201.0]):
            app._review_timer(fake, "timer-practice-n-manual-practice-001")
            fake.click = "Pause review"
            self.assertIsNone(app._review_timer(fake, "timer-practice-n-manual-practice-001"))
            fake.click = "nothing"
            self.assertIsNone(app._review_timer(fake, "timer-practice-n-manual-practice-001"))
            fake.click = "Resume review"
            self.assertIsNone(app._review_timer(fake, "timer-practice-n-manual-practice-001"))
            effort, elapsed = app._review_timer(fake, "timer-practice-n-manual-practice-001")
            self.assertEqual(effort, Decimal("6000.00"))
            self.assertEqual(elapsed, Decimal("6000.00"))
            stored = fake.session_state["workflow_sessions"]["practice:n:manual"].review_intervals["practice-001"][0]
            self.assertEqual(stored["status"], "active")
            self.assertEqual(stored["interruption_history"], [])

    def test_practice_timer_nonce_is_recovered_from_persisted_interval_after_refresh(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        session.checkpoint_review_interval("timer-practice-priornonce-manual-practice-001", "practice-001", "interrupted", "12000", "2026-12-26T00:00:00Z", "15000")
        self.assertEqual(app._session_nonce_from_timing(session, "practice"), "priornonce")

    def test_navigation_and_new_session_checkpoint_and_pause_active_review(self):
        import tempfile
        from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore, new_session
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        timer_key = "timer-practice-old-manual-practice-001"
        session.checkpoint_review_interval(timer_key, "practice-001", "active", "5000", "2026-12-26T00:00:05Z", "5000")
        fake = FakeStreamlit(session_state={
            "practice_session_nonce": "old",
            "workflow_sessions": {"practice:old:manual": session},
            "active_timer_key": timer_key,
            timer_key: {"started": 0.0, "last": 5.0, "active": 5.0, "elapsed": 5.0, "paused": False},
            "research_settings": {},
        })
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0"}), patch.object(app.time, "monotonic", return_value=5.0):
            store = WorkbenchStore(directory)
            # First, workflow navigation pauses at the five-second boundary.
            app._pause_timer_for_navigation(fake, target_key="timer-practice-old-agent-review-practice-001")
            session = fake.session_state["workflow_sessions"]["practice:old:manual"]
            interval = session.review_intervals["practice-001"][0]
            self.assertEqual(interval["active_duration_ms"], "5000.0")
            self.assertEqual(interval["status"], "paused")
            # Starting another session preserves the old paused interval and evidence.
            fake.session_state[timer_key].update({"paused": False, "last": 5.0})
            fake.session_state["active_timer_key"] = timer_key
            with patch.object(app.time, "monotonic", return_value=7.0):
                nonce = app._start_new_practice_session(fake)
            session = fake.session_state["workflow_sessions"]["practice:old:manual"]
            self.assertEqual(session.review_intervals["practice-001"][0]["active_duration_ms"], "7000.0")
            self.assertEqual(session.review_intervals["practice-001"][0]["status"], "paused")
            self.assertIn(f"practice:{nonce}:manual", fake.session_state["workflow_sessions"])
            self.assertEqual(store.load(session.session_id).review_intervals["practice-001"][0]["active_duration_ms"], "7000.0")

    def test_interrupted_timer_resume_immediately_keeps_elapsed_unknown(self):
        import tempfile
        from synthetic_work_economics.experiments.invoice_processing import (
            ManualWorkflow, WorkbenchStore, evaluate_invoice, output_from_evaluation,
            new_session,
        )
        class ResumeFake:
            def __init__(self, state): self.session_state = state
            def button(self, label, **kwargs): return label == "Resume review"
            def rerun(self): self.rerun_count = getattr(self, "rerun_count", 0) + 1
            def warning(self, *args, **kwargs): pass
            def info(self, *args, **kwargs): pass
            def error(self, *args, **kwargs): raise AssertionError(args)
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        key = "timer-practice-resume-manual-practice-001"
        session.checkpoint_review_interval(key, "practice-001", "active", "17000", "2026-12-26T00:00:00Z", "25000")
        with tempfile.TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            store.save(session)
            restored = store.load(session.session_id)
            fake = ResumeFake({"practice_session_nonce": "resume", "workflow_sessions": {"practice:resume:manual": restored}, "active_timer_key": None})
            with patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0"}), patch.object(app.time, "monotonic", return_value=100.0):
                self.assertIsNone(app._review_timer(fake, key))
                effort, elapsed = app._review_timer(fake, key)
            self.assertEqual(effort, Decimal("17000.0"))
            self.assertIsNone(elapsed)
            saved = store.load(session.session_id)
            interval = saved.review_intervals["practice-001"][0]
            self.assertEqual(interval["status"], "active")
            self.assertEqual(interval["effort_completeness"], "partial")
            self.assertEqual(interval["elapsed_completeness"], "unavailable")
            invoice = load_practice_invoices()["practice-001"]
            output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
            run = ManualWorkflow().process(invoice, output=output, timestamp_utc="2026-12-26T00:00:05Z", human_effort_ms=effort, processing_duration_ms=elapsed)
            with patch.object(app, "_public_mode", return_value=False), patch.object(app, "_store", return_value=store):
                app._record_run(fake, invoice, run, "practice")
            terminal = store.load(session.session_id)
            final_event = next(item for item in terminal.completed[invoice.case_id].output["events"] if item["event_type"] == "human_verification")
            self.assertIsNone(final_event["processing_duration_ms"])
            self.assertEqual(terminal.review_intervals[invoice.case_id][0]["elapsed_completeness"], "unavailable")
            exported = app.derived_measurement_export(terminal, app.load_practice_references(), load_practice_invoices())[0]["measurement"]
            self.assertEqual(exported["active_effort_completeness"], "partial")
            self.assertEqual(exported["elapsed_duration_completeness"], "unavailable")

    def test_actual_demonstration_workspace_routing_keeps_the_demonstration_timer(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session
        invoices = load_practice_invoices()
        invoice = invoices["practice-001"]
        session = new_session("demonstration", list(invoices), workflow_id="agent-assisted")
        state = {"workflow_sessions": {"demonstration:demonstration:agent-assisted": session}}
        timer_key = f"timer-demonstration-{invoice.case_id}"
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", side_effect=[0.0, 5.0, 10.0, 15.0]):
            first = FakeStreamlit(session_state=state, click_labels={"Begin review"})
            app._practice_mode(first, invoices, mode="demonstration")
            self.assertEqual(state["active_timer_key"], timer_key)
            rerun = FakeStreamlit(session_state=state, preview=True)
            app._practice_mode(rerun, invoices, mode="demonstration")
            self.assertNotIn("Resume review", rerun.button_calls)
            self.assertFalse(state[timer_key]["paused"])
            submit = FakeStreamlit(session_state=state, disposition="Accept", submit=True)
            app._practice_mode(submit, invoices, mode="demonstration")
        session = state["workflow_sessions"]["demonstration:demonstration:agent-assisted"]
        self.assertIn(invoice.case_id, session.completed)
        self.assertNotIn("Resume review", submit.button_calls)

    def test_demonstration_workspace_reports_paused_and_interrupted_timer_state(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session, now_utc
        invoices = load_practice_invoices()
        invoice = invoices["practice-001"]
        timer_key = f"timer-demonstration-{invoice.case_id}"
        for status, expected, elapsed_complete in (("paused", "Paused", "complete"), ("interrupted", "Interrupted", "unavailable")):
            session = new_session("demonstration", list(invoices), workflow_id="agent-assisted")
            session.checkpoint_review_interval(timer_key, invoice.case_id, status, "1200", now_utc(), "2500" if elapsed_complete == "complete" else None)
            state = {"workflow_sessions": {"demonstration:demonstration:agent-assisted": session}}
            if status == "paused":
                state[timer_key] = {"started": 10.0, "last": 12.0, "active": 1.2, "elapsed": 2.5, "paused": True}
            fake = FakeStreamlit(session_state=state)
            with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=20.0):
                app._practice_mode(fake, invoices, mode="demonstration")
            status_metric = next(args for args, _kwargs in fake.metrics if args[0] == "Review status")
            self.assertEqual(status_metric[1], expected)
            self.assertIn("Resume review", fake.button_calls)
            self.assertNotIn("Submit disposition", fake.button_calls, "paused or interrupted review must not expose editable disposition controls")

    def test_primary_failure_message_identifies_invalid_json_and_preserves_failure_classes(self):
        from dataclasses import replace
        invoice = load_practice_invoices()["practice-001"]
        base = app._demo_output(invoice)
        expected = {
            "timeout": "The client request timed out.",
            "provider_failure": "The provider request failed.",
            "invalid_json": "The provider completed, but its response was not valid JSON.",
            "invalid_output": "The response did not match the required output structure.",
            "contract_validation": "The response failed output contract validation.",
        }
        for failure_type, message in expected.items():
            with self.subTest(failure_type=failure_type):
                failed = replace(base, processing_status="failed", failure_type=failure_type)
                self.assertEqual(app._workflow_failure_message(failed), message)

    def _failed_agent_workspace(self, failure_type="timeout"):
        from dataclasses import replace
        from synthetic_work_economics.experiments.invoice_processing import (
            ExecutionAttemptRecord, contract_to_dict, evaluate_invoice,
            output_from_evaluation, new_session, now_utc,
        )
        invoice = load_practice_invoices()["practice-001"]
        failed = replace(output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice)), processing_status="failed", failure_type=failure_type)
        session = new_session("practice", list(load_practice_invoices()), workflow_id="agent-assisted")
        session.settings.update({"practice_recovery_attempts": 1, "currency": "USD"})
        session.record_attempt(ExecutionAttemptRecord("failed-practice-001", invoice.case_id, 1, "installed-model-a", "digest-a", {}, "error", "timeout", now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(failed), "events": [], "execution_records": []}))
        state = {"practice_session_nonce": "route", "workflow_sessions": {"practice:route:agent-assisted": session}}
        return invoice, session, failed, state

    def test_actual_agent_recovery_route_allows_model_selection_and_attempt(self):
        from synthetic_work_economics.experiments.invoice_processing import (
            EventLog, WorkflowRun, evaluate_invoice, output_from_evaluation, now_utc,
        )
        from synthetic_work_economics.models import ModelIdentity
        invoice, session, _failed, state = self._failed_agent_workspace()
        model = ModelIdentity("ollama", "installed-model-b")
        state["ollama-models-practice-route-practice-001"] = [model]
        state["research_settings"] = {"currency": "USD", "practice_recovery_attempts": 1}
        recovery_key = f"timer-practice-route-agent-recovery-{invoice.case_id}"
        workflow = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Begin review"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=1.0):
            app._practice_mode(workflow, load_practice_invoices())
        self.assertEqual(state["active_timer_key"], recovery_key)
        self.assertFalse(state[recovery_key]["paused"])

        completed_output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        execution = WorkflowRun(invoice.case_id, "agent-assisted", completed_output, (EventLog(invoice.case_id, "agent-assisted", "model_execution_completed", now_utc()),), initial_output=completed_output)
        class ReplacementWorkflow:
            def process(self, invoice_arg, *, timestamp_utc, human_effort_ms): return execution
        rerun = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Run replacement model"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=2.0), patch.object(app, "AgentAssistedWorkflow", return_value=ReplacementWorkflow()):
            app._practice_mode(rerun, load_practice_invoices())
        self.assertIn("Installed Ollama model", rerun.labels)
        self.assertIn("Run replacement model", rerun.button_calls)
        session = state["workflow_sessions"]["practice:route:agent-assisted"]
        self.assertEqual(len(session.execution_attempts[invoice.case_id]), 2)
        self.assertEqual(session.execution_attempts[invoice.case_id][-1]["model_name"], model.model_name)
        self.assertTrue(state[recovery_key]["paused"], "replacement inference begins after recovery timing is checkpointed")
        self.assertNotIn("Resume review", rerun.button_calls)

    def test_agent_workspace_primary_banner_names_invalid_json(self):
        invoice, _session, _failed, state = self._failed_agent_workspace("invalid_json")
        timer_key = f"timer-practice-route-agent-recovery-{invoice.case_id}"
        state[timer_key] = {"started": 1.0, "last": 1.0, "active": 0.0, "elapsed": 0.0, "paused": False}
        state["active_timer_key"] = timer_key
        state["ollama-models-practice-route-practice-001"] = []
        fake = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=2.0):
            app._practice_mode(fake, load_practice_invoices())
        errors = [str(args[0]) for kind, args in fake.messages if kind == "error"]
        self.assertTrue(any("response was not valid JSON" in message for message in errors), errors)
        self.assertTrue(any("Acceptance is blocked" in message for message in errors), errors)

    def test_actual_agent_recovery_route_can_close_as_technical_failure(self):
        invoice, session, _failed, state = self._failed_agent_workspace()
        state["ollama-models-practice-route-practice-001"] = []
        start = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Begin review"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=1.0):
            app._practice_mode(start, load_practice_invoices())
        close = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Close invoice as technical failure"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=2.0):
            app._practice_mode(close, load_practice_invoices())
        session = state["workflow_sessions"]["practice:route:agent-assisted"]
        saved = session.completed[invoice.case_id]
        self.assertEqual(saved.output["terminal_status"], "technical_failure")
        self.assertIn("Close invoice as technical failure", close.button_calls)
        self.assertIsNone(state["active_timer_key"])
        self.assertEqual(session.review_intervals[invoice.case_id][0]["status"], "completed")

    def test_interrupted_agent_execution_is_persisted_before_rerun_exception_escapes(self):
        from synthetic_work_economics.experiments.invoice_processing import WorkbenchStore, new_session
        from synthetic_work_economics.models import ModelIdentity
        invoice = load_practice_invoices()["practice-001"]
        session = new_session("practice", list(load_practice_invoices()), workflow_id="agent-assisted")
        model = ModelIdentity("ollama", "interrupt-model", digest="sha256:interrupt")
        state = {
            "practice_session_nonce": "interrupt",
            "workflow_sessions": {"practice:interrupt:agent-assisted": session},
            "research_settings": {"currency": "USD", "ollama_timeout_seconds": 180},
            "ollama-models-practice-interrupt-practice-001": [model],
        }

        class StreamlitRerun(BaseException):
            pass

        class InterruptedWorkflow:
            def process(self, *args, **kwargs):
                raise StreamlitRerun()

        fake = FakeStreamlit(session_state=state, click_labels={"Run agent once"})
        with TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            store.save(session)
            with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "0"}), \
                 patch.object(app, "_store", return_value=store), \
                 patch.object(app, "OllamaProvider", return_value=object()), \
                 patch.object(app, "AgentAssistedWorkflow", return_value=InterruptedWorkflow()):
                with self.assertRaises(StreamlitRerun):
                    app._agent_case(fake, invoice)

            durable = store.load(session.session_id)
            attempts = durable.execution_attempts[invoice.case_id]
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0]["failure_reason"], "execution_interrupted")
            self.assertEqual(attempts[0]["model_digest"], "sha256:interrupt")
            self.assertEqual(attempts[0]["runtime_configuration"]["timeout_seconds"], 180)
            self.assertIsNone(attempts[0]["payload"]["inference_cost"])
            self.assertEqual(durable.active_operations, {})
            self.assertFalse(state["execution-active-practice-interrupt-practice-001"])

    def test_actual_practice_route_requires_and_records_material_reprocessing_authorization(self):
        from dataclasses import replace
        from synthetic_work_economics.experiments.invoice_processing import (
            Decision, ExecutionAttemptRecord, EventLog, WorkflowOutput, contract_to_dict,
            evaluate_invoice, output_from_evaluation, now_utc, new_session, validate_workflow_output,
        )
        from synthetic_work_economics.experiments.invoice_processing.grounding import ground_workflow_output
        from synthetic_work_economics.experiments.invoice_processing.behavioral import assess_initial_behavior, assessment_to_dict
        from synthetic_work_economics.models import ModelIdentity
        invoice = load_practice_invoices()["practice-001"]
        correct = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        fields = dict(correct.fields)
        fields["total"] = replace(fields["total"], extracted=Decimal("1.00"), validated=Decimal("1.00"))
        deficient = WorkflowOutput(invoice.case_id, "agent-assisted", fields, (), (), Decision.ACCEPT)
        validation, _ = validate_workflow_output(invoice, deficient)
        grounding = ground_workflow_output(invoice, deficient)
        session = new_session("practice", list(load_practice_invoices()), workflow_id="agent-assisted")
        session.settings.update({"currency": "USD", "practice_recovery_attempts": 1})
        assessment = assess_initial_behavior(invoice, deficient, grounding, validation, attempt_id="initial", model_identity="model-a")
        session.record_attempt(ExecutionAttemptRecord("initial", invoice.case_id, 1, "model-a", "digest-a", {}, "completed", None, now_utc(), {"output": contract_to_dict(deficient), "behavioral_assessment": assessment_to_dict(assessment)}))
        initial_run = app.WorkflowRun(invoice.case_id, "agent-assisted", deficient, (), initial_output=deficient, initial_validation=validation, initial_grounding=grounding)
        nonce = "q-recovery"
        state_prefix = f"practice-{nonce}-{invoice.case_id}"
        state = {
            "practice_session_nonce": nonce,
            "workflow_sessions": {f"practice:{nonce}:agent-assisted": session},
            f"agent-run-{state_prefix}-record": initial_run,
            f"ollama-models-{state_prefix}": [ModelIdentity("ollama", "model-b", digest="digest-b")],
            "research_settings": {"currency": "USD", "practice_recovery_attempts": 1},
        }
        replacement = app.WorkflowRun(invoice.case_id, "agent-assisted", correct, (EventLog(invoice.case_id, "agent-assisted", "model_execution_completed", now_utc()),), initial_output=correct, initial_validation=validate_workflow_output(invoice, correct)[0], initial_grounding=ground_workflow_output(invoice, correct))
        class ReplacementWorkflow:
            def process(self, invoice_arg, *, timestamp_utc, human_effort_ms):
                return replacement
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app, "AgentAssistedWorkflow", return_value=ReplacementWorkflow()), patch.object(app.time, "monotonic", return_value=1.0):
            start = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Begin review"})
            app._practice_mode(start, load_practice_invoices())
            self.assertIn("Authorize one reprocessing attempt", start.button_calls)
            authorize = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Authorize one reprocessing attempt"})
            app._practice_mode(authorize, load_practice_invoices())
            self.assertTrue(state[f"material-recovery-authorized-{state_prefix}"])
            execute = FakeStreamlit(session_state=state, radio_values={"Workflow": "Agent-assisted workflow"}, click_labels={"Run replacement model"})
            app._practice_mode(execute, load_practice_invoices())
        attempts = session.execution_attempts[invoice.case_id]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[1]["recovery_reason"], "material_deficiency")
        self.assertEqual(attempts[0]["payload"]["output"]["fields"]["total"]["extracted"], "1.00")

    def test_actual_practice_route_resumes_interrupted_review_without_complete_elapsed_time(self):
        from synthetic_work_economics.experiments.invoice_processing import new_session, now_utc
        invoices = load_practice_invoices()
        invoice = invoices["practice-001"]
        session = new_session("practice", list(invoices), workflow_id="manual")
        timer_key = f"timer-practice-interrupted-manual-{invoice.case_id}"
        session.checkpoint_review_interval(timer_key, invoice.case_id, "active", "12000", now_utc(), "18000")
        state = {"practice_session_nonce": "interrupted", "workflow_sessions": {"practice:interrupted:manual": session}}
        fake = FakeStreamlit(session_state=state, radio_values={"Workflow": "Manual workflow"}, click_labels={"Resume review"})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}), patch.object(app.time, "monotonic", return_value=20.0):
            app._practice_mode(fake, invoices)
        self.assertEqual(state["active_timer_key"], timer_key)
        self.assertFalse(state[timer_key]["paused"])
        self.assertTrue(state[timer_key]["elapsed_incomplete"])
        self.assertIn("Resume review", fake.button_calls)
        session = state["workflow_sessions"]["practice:interrupted:manual"]
        self.assertEqual(session.review_intervals[invoice.case_id][0]["elapsed_completeness"], "unavailable")

    def test_execution_evidence_formats_dollars_cents_unknown_and_confirmed_zero(self):
        from dataclasses import replace
        from synthetic_work_economics.providers.base import ExecutionRecord
        record = ExecutionRecord(
            "ollama", "demo", "demo", None, 1000, 1000, "provider_native", "provider_native",
            None, None, Decimal("2000"), None, "completed", "2026-12-26T00:00:00Z", "practice-001", "money-run",
            pricing_input_rate_per_million=Decimal("1"), pricing_output_rate_per_million=Decimal("2"), pricing_currency="USD",
        )
        priced = FakeStreamlit()
        app._render_execution_evidence(priced, record)
        rendered = " ".join(str(item) for item in priced.writes)
        self.assertIn("$0.001 USD", rendered)
        self.assertIn("$0.002 USD", rendered)
        self.assertIn("$0.003 USD", rendered)
        self.assertIn("Execution measurements and technical evidence", priced.labels)
        self.assertIn("Native termination reason: Unknown", rendered)

        unknown = FakeStreamlit()
        app._render_execution_evidence(unknown, replace(record, pricing_input_rate_per_million=None, pricing_output_rate_per_million=None))
        self.assertTrue(any("Illustrative token cost: Unknown" in str(item) for item in unknown.writes))

        zero = FakeStreamlit()
        app._render_execution_evidence(zero, replace(record, pricing_input_rate_per_million=Decimal("0"), pricing_output_rate_per_million=Decimal("0")))
        self.assertTrue(any("$0.00 USD" in str(item) and "confirmed zero" in str(item) for item in zero.writes))

    def test_native_termination_reason_survives_session_store_and_evidence_export(self):
        import json
        import tempfile
        from synthetic_work_economics.experiments.invoice_processing import ExecutionAttemptRecord, WorkbenchStore, contract_to_dict, new_session, now_utc
        from synthetic_work_economics.providers.base import ExecutionRecord
        invoice = load_practice_invoices()["practice-001"]
        record = ExecutionRecord("ollama", "model", "model", "sha", 10, 5, "provider_native", "provider_native", None, None, Decimal("250"), None, "completed", now_utc(), invoice.case_id, "stop-run", "{}", termination_reason="stop")
        session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
        session.record_attempt(ExecutionAttemptRecord("stop-attempt", invoice.case_id, 1, "model", "sha", {}, "completed", None, now_utc(), {"execution_records": [contract_to_dict(record)]}))
        with tempfile.TemporaryDirectory() as directory:
            store = WorkbenchStore(directory)
            path = store.save(session)
            restored = store.load(session.session_id)
            self.assertEqual(restored.execution_attempts[invoice.case_id][0]["payload"]["execution_records"][0]["termination_reason"], "stop")
            exported = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(exported["execution_attempts"][invoice.case_id][0]["payload"]["execution_records"][0]["termination_reason"], "stop")

    def test_hypothetical_calculator_keeps_long_inputs_in_max_two_column_rows(self):
        from synthetic_work_economics.economics.workbench import _hypothetical
        fake = FakeStreamlit()
        _hypothetical(fake)
        self.assertTrue(all(size <= 3 for size in fake.column_sizes[:11]), fake.column_sizes)

    def test_token_cost_matches_results_and_exported_measurement(self):
        from synthetic_work_economics.experiments.invoice_processing import (
            DecisionRecord, EventLog, ExecutionAttemptRecord, contract_to_dict,
            evaluate_invoice, output_from_evaluation, new_session, now_utc,
        )
        invoice = load_practice_invoices()["practice-001"]
        output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        model_record = {"run_id": "money-run", "input_tokens": 1000, "output_tokens": 1000, "total_duration_ms": "2000", "client_elapsed_ms": "2500", "pricing_input_rate_per_million": "1", "pricing_output_rate_per_million": "2", "pricing_currency": "USD"}
        model_event = EventLog(invoice.case_id, "agent-assisted", "model_execution_completed", now_utc(), processing_duration_ms="2500", model_execution_duration_ms="2000", input_tokens=1000, output_tokens=1000, inference_cost="0.003")
        session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
        session.settings.update({"hourly_labor_rate": "0", "currency": "USD", "inference_cost_basis": "illustrative_token_pricing"})
        session.checkpoint_review_interval("timer-practice-money-agent-review-practice-001", invoice.case_id, "completed", "0", now_utc(), "1000")
        session.record_attempt(ExecutionAttemptRecord("money-attempt", invoice.case_id, 1, "demo", "digest", {}, "completed", None, now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(output), "events": [contract_to_dict(model_event)], "execution_records": [model_record]}))
        human_event = EventLog(invoice.case_id, "agent-assisted", "human_verification", now_utc(), processing_duration_ms="1000", active_human_effort_ms="0", inference_cost=None, verification_events=1)
        session.record_decision(DecisionRecord(invoice.case_id, "agent-assisted", output.decision.value, now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(output), "reviewed_output": contract_to_dict(output), "execution_records": [model_record], "events": [contract_to_dict(model_event), contract_to_dict(human_event)]}))
        fake = FakeStreamlit(session_state={"workflow_sessions": {"money-session": session}})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}):
            app._results(fake)
        result = app.reconstruct_session_results(session, app.load_practice_references(), load_practice_invoices())[0]
        self.assertEqual(result.measurement.inference_cost, Decimal("0.003"))
        self.assertTrue(result.measurement.inference_cost_complete)
        self.assertIsNone(result.measurement.end_to_end_elapsed_ms)
        self.assertEqual(result.measurement.human_review_elapsed_ms, Decimal("1000"))
        exported = app.derived_measurement_export(session, app.load_practice_references(), load_practice_invoices())[0]
        self.assertEqual(exported["measurement"]["inference_cost"], "0.003")
        self.assertIsNone(exported["measurement"]["end_to_end_elapsed_ms"])
        self.assertTrue(any("Modeled generation cost: $0.003" in str(item) for item in fake.writes))

    def test_recovery_effort_survives_reruns_and_is_idempotent(self):
        state = {}
        app._accumulate_recovery_interval(state, "case", Decimal("15000"), Decimal("15000"), "attempt-2")
        # Simulated reviewer widget reruns must not consume accumulated values.
        self.assertEqual(Decimal(state["recovery-effort-case"]), Decimal("15000"))
        app._accumulate_recovery_interval(state, "case", Decimal("15000"), Decimal("15000"), "attempt-2")
        app._accumulate_recovery_interval(state, "case", Decimal("0"), Decimal("0"), "attempt-3")
        total = Decimal(state["recovery-effort-case"]) + Decimal("8000")
        self.assertEqual(total, Decimal("23000"))

    def test_results_render_completed_practice_case_with_financial_exposure(self):
        from synthetic_work_economics.experiments.invoice_processing import (
            DecisionRecord, EventLog, evaluate_invoice, output_from_evaluation,
            new_session, contract_to_dict, now_utc,
        )
        invoice = load_practice_invoices()["practice-003"]
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        events = [
            EventLog(invoice.case_id, "manual", "input_received", now_utc()),
            EventLog(invoice.case_id, "manual", "human_verification", now_utc(), processing_duration_ms="8000", active_human_effort_ms="8000", verification_events=1),
            EventLog(invoice.case_id, "manual", "final_disposition", now_utc(), final_disposition=output.decision),
            EventLog(invoice.case_id, "manual", "case_completed", now_utc()),
        ]
        session = new_session("practice", [invoice.case_id], workflow_id="manual")
        session.settings = {"hourly_labor_rate": "60", "compute_cost_per_second": None}
        session.record_decision(DecisionRecord(invoice.case_id, "manual", output.decision.value, now_utc(), {"output": contract_to_dict(output), "reviewed_output": contract_to_dict(output), "events": [contract_to_dict(event) for event in events], "execution_records": []}))
        fake = FakeStreamlit()
        fake.session_state["workflow_sessions"] = {"manual-test": session}
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}):
            app._results(fake)
        self.assertTrue(fake.dataframes)
        rendered_rows = next(args[0] for args in fake.dataframes if args[0] and "Case" in args[0][0] and "Outcome" in args[0][0])
        self.assertEqual(rendered_rows[0]["Case"], "practice-003")
        self.assertEqual(rendered_rows[0]["Outcome"], "Correctly Escalated")
        self.assertTrue(any(args[0] == "Financial exposure" for args, _ in fake.metrics))
        self.assertTrue(fake.charts)

    def test_results_include_known_cost_from_unfinished_failed_attempt_without_counting_outcome(self):
        from synthetic_work_economics.experiments.invoice_processing import EventLog, ExecutionAttemptRecord, WorkbenchSession, new_session, contract_to_dict, now_utc
        invoice = load_practice_invoices()["practice-003"]
        session = new_session("practice", list(load_practice_invoices()), workflow_id="agent-assisted")
        session.settings.update({"hourly_labor_rate": "60", "currency": "USD", "compute_cost_per_second": "0.1", "inference_cost_basis": "local_compute_allocation"})
        session.checkpoint_review_interval("timer-practice-session-agent-recovery-practice-003", invoice.case_id, "paused", "60000", now_utc(), "75000")
        event = EventLog(invoice.case_id, "agent-assisted", "model_execution_failed", now_utc(), processing_duration_ms="2300", model_execution_duration_ms="2000", input_tokens=100, output_tokens=20, inference_cost="0.23")
        session.record_attempt(ExecutionAttemptRecord("attempt-practice-003", invoice.case_id, 1, "local-model", "digest", {"inference_cost_basis": "local_compute_allocation"}, "error", "timeout", now_utc(), {"source_invoice": contract_to_dict(invoice), "events": [contract_to_dict(event)], "execution_records": []}))
        fake = FakeStreamlit(session_state={"workflow_sessions": {"test-agent": session}})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}):
            app._results(fake)
        pending_table = next(args[0] for args in fake.dataframes if args[0] and "Case" in args[0][0] and "State" in args[0][0])
        failed_case = next(row for row in pending_table if row["Case"] == invoice.case_id)
        self.assertEqual(failed_case["State"], "Awaiting Recovery")
        self.assertEqual(failed_case["Known inference cost"], "$0.23 known; partial")
        self.assertEqual(failed_case["Known labor cost"], "$1.00 known; partial")
        self.assertTrue(any(args[0] == "Cases attempted" and args[1] == 1 for args, _ in fake.metrics))
        self.assertTrue(any(args[0] == "Completed dispositions" and args[1] == 0 for args, _ in fake.metrics))

    def test_pending_human_effort_flows_through_store_results_and_export_then_counts_once(self):
        import json
        import tempfile
        from synthetic_work_economics.experiments.invoice_processing import (
            DecisionRecord, EventLog, ManualWorkflow, WorkbenchStore, contract_to_dict,
            evaluate_invoice, output_from_evaluation, new_session, now_utc,
        )
        invoice = load_practice_invoices()["practice-001"]
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        session.settings.update({"hourly_labor_rate": "60", "currency": "USD"})
        session.checkpoint_review_interval("timer-practice-pending-manual-practice-001", invoice.case_id, "paused", "60000", now_utc(), "72000")
        with tempfile.TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0"}):
            store = WorkbenchStore(directory)
            store.save(session)
            pending = FakeStreamlit()
            app._results(pending)
            pending_table = next(args[0] for args in pending.dataframes if args and args[0] and args[0][0].get("Case") == invoice.case_id)
            row = next(item for item in pending_table if item["Case"] == invoice.case_id)
            self.assertEqual(row["Active human effort"], "1 min 0.0 s known; partial")
            self.assertEqual(row["Known labor cost"], "$1.00 known; partial")
            self.assertEqual(len(pending.downloads), 1)
            pending_export = json.loads(pending.downloads[0][0][1])
            pending_measure = next(item for item in pending_export["derived_measurements"] if item["case_id"] == invoice.case_id)
            self.assertEqual(pending_measure["measurement"]["active_human_effort_ms"], "60000")
            self.assertEqual(pending_measure["measurement"]["active_effort_completeness"], "partial")

            output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
            run = ManualWorkflow().process(invoice, output=output, timestamp_utc=now_utc(), human_effort_ms=Decimal("60000"), processing_duration_ms=None)
            fake = FakeStreamlit(session_state={"practice_session_nonce": session.session_id, "workflow_sessions": {f"practice:{session.session_id}:manual": store.load(session.session_id)}})
            # Persist via the same application helper used by submission.
            with patch.object(app, "_public_mode", return_value=False), patch.object(app, "_store", return_value=store):
                app._record_run(fake, invoice, run, "practice")
            terminal = store.load(session.session_id)
            result = app.reconstruct_session_results(terminal, app.load_practice_references(), load_practice_invoices())[0]
            self.assertEqual(result.measurement.active_human_effort_ms, Decimal("60000"))
            self.assertEqual(result.measurement.active_effort_completeness, "complete")

    def test_attempt_completeness_stays_partial_in_results_and_local_scenario(self):
        from synthetic_work_economics.experiments.invoice_processing import (
            DecisionRecord, EventLog, ExecutionAttemptRecord, contract_to_dict,
            evaluate_invoice, output_from_evaluation, new_session, now_utc,
        )
        invoice = load_practice_invoices()["practice-001"]
        output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        session = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
        session.settings.update({"hourly_labor_rate": "60", "compute_cost_per_second": "0", "currency": "USD", "inference_cost_basis": "local_compute_allocation"})
        failure_record = {"run_id": "failed-run", "input_tokens": None, "output_tokens": None, "total_duration_ms": None, "client_elapsed_ms": None}
        success_record = {"run_id": "success-run", "input_tokens": 100, "output_tokens": 50, "total_duration_ms": "4000", "client_elapsed_ms": "4500", "pricing_input_rate_per_million": None, "pricing_output_rate_per_million": None}
        failed_event = EventLog(invoice.case_id, "agent-assisted", "model_execution_failed", now_utc(), processing_duration_ms=None, model_execution_duration_ms=None, inference_cost=None)
        success_event = EventLog(invoice.case_id, "agent-assisted", "model_execution_completed", now_utc(), processing_duration_ms="4500", model_execution_duration_ms="4000", input_tokens=100, output_tokens=50, inference_cost="0.20")
        session.record_attempt(ExecutionAttemptRecord("failed-attempt", invoice.case_id, 1, "model-a", "digest-a", {}, "error", "timeout", now_utc(), {"source_invoice": contract_to_dict(invoice), "events": [contract_to_dict(failed_event)], "execution_records": [failure_record]}))
        session.record_attempt(ExecutionAttemptRecord("success-attempt", invoice.case_id, 2, "model-b", "digest-b", {}, "completed", None, now_utc(), {"source_invoice": contract_to_dict(invoice), "events": [contract_to_dict(success_event)], "execution_records": [success_record]}, recovery_reason="technical_failure"))
        session.checkpoint_review_interval("timer-practice-n-agent-review-practice-001", invoice.case_id, "completed", "8000", now_utc(), "10000")
        final_event = EventLog(invoice.case_id, "agent-assisted", "human_verification", now_utc(), processing_duration_ms="10000", active_human_effort_ms="8000", inference_cost=None, verification_events=1)
        session.record_decision(DecisionRecord(invoice.case_id, "agent-assisted", output.decision.value, now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(output), "reviewed_output": contract_to_dict(output), "execution_records": [success_record], "events": [contract_to_dict(success_event), contract_to_dict(final_event)]}))

        class ScenarioFake(FakeStreamlit):
            def selectbox(self, label, values, **kwargs):
                self.labels.append(label)
                if label == "Scenario compute allocation":
                    return "Configured"
                return values[kwargs.get("index", 0)]
        fake = ScenarioFake(session_state={"workflow_sessions": {"agent-test": session}})
        with patch.dict("os.environ", {"SWE_PUBLIC_MODE": "1"}):
            app._results(fake)
        result = app.reconstruct_session_results(session, app.load_practice_references(), load_practice_invoices())[0]
        self.assertEqual(result.measurement.inference_cost, Decimal("0.20"))
        self.assertFalse(result.measurement.inference_cost_complete)
        self.assertEqual(result.measurement.model_execution_duration_ms, Decimal("4000"))
        self.assertFalse(result.measurement.provider_duration_complete)
        self.assertIsNone(result.measurement.local_compute_alternative)
        joined = " ".join(str(write) for write in fake.writes)
        self.assertIn("$0.20 known; partial", joined)
        self.assertIn("processing-cost subtotal: $0.33 known; partial", joined)
        self.assertIn("Illustrative scenario workflow cost: Unknown", joined)
        case_rows = next(args[0] for args in fake.dataframes if args and args[0] and args[0][0].get("Case") == invoice.case_id)
        self.assertEqual(case_rows[0]["Provider duration completeness"], "Partial / unavailable")
        self.assertIn("partial", case_rows[0]["Inference cost"])

    def test_end_to_end_elapsed_remains_unknown_across_completed_and_interrupted_workflows(self):
        from synthetic_work_economics.experiments.invoice_processing import (
            DecisionRecord, EventLog, ExecutionAttemptRecord, contract_to_dict,
            evaluate_invoice, output_from_evaluation, new_session, now_utc,
        )
        invoices = load_practice_invoices()
        invoice = invoices["practice-001"]
        references = app.load_practice_references()
        manual = new_session("practice", [invoice.case_id], workflow_id="manual")
        manual.checkpoint_review_interval("timer-practice-m-manual-practice-001", invoice.case_id, "completed", "800", now_utc(), "1200")
        manual_output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        manual_event = EventLog(invoice.case_id, "manual", "human_verification", now_utc(), processing_duration_ms="1200", active_human_effort_ms="800", verification_events=1)
        manual.record_decision(DecisionRecord(invoice.case_id, "manual", manual_output.decision.value, now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(manual_output), "reviewed_output": contract_to_dict(manual_output), "events": [contract_to_dict(manual_event)]}))

        agent = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
        first_failed_event = EventLog(invoice.case_id, "agent-assisted", "model_execution_failed", now_utc(), processing_duration_ms="1100", inference_cost=None)
        successful_model_event = EventLog(invoice.case_id, "agent-assisted", "model_execution_completed", now_utc(), processing_duration_ms="2400", model_execution_duration_ms="2000", input_tokens=20, output_tokens=10, inference_cost="0.01")
        success = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        first_record = {"run_id": "duration-failed", "input_tokens": None, "output_tokens": None, "total_duration_ms": None, "client_elapsed_ms": "1100"}
        second_record = {"run_id": "duration-success", "input_tokens": 20, "output_tokens": 10, "total_duration_ms": "2000", "client_elapsed_ms": "2400"}
        agent.record_attempt(ExecutionAttemptRecord("duration-attempt-1", invoice.case_id, 1, "model-a", "a", {}, "error", "timeout", now_utc(), {"events": [contract_to_dict(first_failed_event)], "execution_records": [first_record]}))
        agent.record_attempt(ExecutionAttemptRecord("duration-attempt-2", invoice.case_id, 2, "model-b", "b", {}, "completed", None, now_utc(), {"events": [contract_to_dict(successful_model_event)], "execution_records": [second_record]}, recovery_reason="technical_failure"))
        agent.checkpoint_review_interval("timer-practice-a-agent-review-practice-001", invoice.case_id, "completed", "5000", now_utc(), "7000")
        verified_event = EventLog(invoice.case_id, "agent-assisted", "human_verification", now_utc(), processing_duration_ms="7000", active_human_effort_ms="5000", verification_events=1)
        agent.record_decision(DecisionRecord(invoice.case_id, "agent-assisted", success.decision.value, now_utc(), {"source_invoice": contract_to_dict(invoice), "output": contract_to_dict(success), "reviewed_output": contract_to_dict(success), "execution_records": [second_record], "events": [contract_to_dict(successful_model_event), contract_to_dict(verified_event)]}))

        interrupted = new_session("practice", [invoice.case_id], workflow_id="agent-assisted")
        interrupted.record_attempt(ExecutionAttemptRecord("duration-interrupted", invoice.case_id, 1, "model-a", "a", {}, "error", "timeout", now_utc(), {"events": [contract_to_dict(first_failed_event)], "execution_records": [first_record]}))
        interrupted.checkpoint_review_interval("timer-practice-i-agent-recovery-practice-001", invoice.case_id, "interrupted", "900", now_utc(), None)

        for session in (manual, agent, interrupted):
            with self.subTest(workflow=session.workflow_id, completed=bool(session.completed)):
                result = app.reconstruct_session_results(session, references, invoices)[0]
                self.assertIsNone(result.measurement.end_to_end_elapsed_ms)
                exported = app.derived_measurement_export(session, references, invoices)[0]["measurement"]
                self.assertIsNone(exported["end_to_end_elapsed_ms"])
        agent_result = app.reconstruct_session_results(agent, references, invoices)[0]
        self.assertEqual(agent_result.attempt_count, 2)
        self.assertEqual(agent_result.measurement.client_elapsed_ms, Decimal("3500"))
        self.assertEqual(agent_result.measurement.human_review_elapsed_ms, Decimal("7000"))
        interrupted_result = app.reconstruct_session_results(interrupted, references, invoices)[0]
        self.assertEqual(interrupted_result.measurement.elapsed_duration_completeness, "unavailable")
        self.assertEqual(interrupted_result.measurement.client_elapsed_ms, Decimal("1100"))

    def test_manual_form_requires_explicit_accept_action_and_builds_line_fields(self):
        invoice = load_practice_invoices()["practice-001"]
        idle = FakeStreamlit()
        output, action = app._output_editor(idle, invoice, "manual", key_prefix="idle")
        self.assertIsNone(output)
        self.assertIsNone(action)
        output, action, submitted, _ = self._submit_after_check(invoice, "manual", prefix="submit")
        self.assertEqual(action, "Accept")
        self.assertEqual(output.decision.value, "Accept")
        self.assertIn("line_items[0].quantity", output.fields)
        self.assertNotIn("Escalate", [label for label in submitted.labels if label in {"Accept", "Escalate"}])

    def test_manual_reviewer_can_preview_persistent_validation_before_submission(self):
        state = {}
        invoice = load_practice_invoices()["practice-003"]
        preview = FakeStreamlit(preview=True, session_state=state)
        output, action = app._output_editor(preview, invoice, "manual", key_prefix="preview-case")
        self.assertIsNone(output)
        self.assertIsNone(action)
        self.assertTrue(any("Deterministic verification preview" in label for label in preview.labels))
        self.assertIn("preview-case-verification-preview", state)
        self.assertEqual(preview.radio_calls[0][1]["index"], None)
        submit = FakeStreamlit(disposition="Escalate", reason="ARITHMETIC_DISCREPANCY", submit=True, session_state=state)
        output, action = app._output_editor(submit, invoice, "manual", key_prefix="preview-case")
        self.assertIsNotNone(output)
        self.assertIn("Disposition", [args[0][0] for args in submit.radio_calls])
        self.assertEqual(action, "Escalate")
        self.assertIn("preview-case-verification-preview", state)

    def test_untouched_manual_form_has_no_validation_failure_panel(self):
        invoice = load_practice_invoices()["practice-001"]
        fake = FakeStreamlit()
        output, action = app._output_editor(fake, invoice, "manual", key_prefix="untouched")
        self.assertIsNone(output)
        self.assertIsNone(action)
        self.assertFalse(any("validation" in label.lower() or "grounding" in label.lower() for label in fake.labels))
        self.assertFalse(any(kind == "error" for kind, _ in fake.messages))
        self.assertTrue(any(kind == "warning" for kind, _ in fake.messages))
        defaults = dict(fake.text_input_defaults)
        self.assertEqual(defaults["Supplier name"], "")
        self.assertEqual(defaults["Invoice identifier"], "")
        self.assertEqual(defaults["Invoice total"], "")

    def test_manual_blank_values_are_reported_as_reviewer_not_entered(self):
        from synthetic_work_economics.experiments.invoice_processing import Decision, FieldClassification, FieldState, WorkflowOutput, ground_workflow_output
        invoice = load_practice_invoices()["practice-001"]
        output = WorkflowOutput(invoice.case_id, "manual", {"invoice_id": FieldState(FieldClassification.REQUIRED, unresolved="not entered by reviewer")}, (), (), Decision.ACCEPT)
        finding = next(item for item in ground_workflow_output(invoice, output).findings if item.field_name == "invoice_id")
        self.assertEqual(finding.status, "not_entered")
        self.assertIn("reviewer has not entered", finding.detail)

    def test_manual_editor_does_not_load_reference_answers_and_keeps_notes(self):
        invoice = load_practice_invoices()["practice-001"]
        state = {}
        with patch.object(app, "load_practice_references", side_effect=AssertionError("reference access is prohibited during review")):
            check = FakeStreamlit(preview=True, session_state=state)
            app._output_editor(check, invoice, "manual", key_prefix="no-answer-key")
            submit = FakeStreamlit(disposition="Escalate", reason="MISSING_REQUIRED_FIELD", submit=True, session_state=state)
            submit.text_area = lambda label, value="", **kwargs: "checked source totals"
            output, _ = app._output_editor(submit, invoice, "manual", key_prefix="no-answer-key")
        self.assertEqual(output.required_escalation_fields["reviewer_notes"], "checked source totals")
        self.assertNotIn("Validation findings (one per line)", submit.labels)
        self.assertNotIn("Discrepancy indicators (one per line)", submit.labels)

    def test_reviewer_correction_requires_fresh_check_and_preserves_initial_output(self):
        from synthetic_work_economics.experiments.invoice_processing import Decision, FieldClassification, FieldState, WorkflowOutput, evaluate_invoice, output_from_evaluation, validate_workflow_output
        invoice = load_practice_invoices()["practice-001"]
        complete = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        original_fields = dict(complete.fields)
        original_fields["invoice_id"] = FieldState(FieldClassification.REQUIRED, extracted="WRONG")
        original = WorkflowOutput(invoice.case_id, "agent-assisted", original_fields, (), (), Decision.ESCALATE, "FIELD_MISMATCH")
        prefix = "correction"
        state = {}
        widget_values = {f"{prefix}-id": "NW-1001"}
        idle = FakeStreamlit(session_state=state, widget_values=widget_values)
        app._output_editor(idle, invoice, "agent-assisted", initial=original, attention_fields={"invoice_id"}, key_prefix=prefix)
        self.assertFalse(idle.radio_calls)
        checked = FakeStreamlit(preview=True, session_state=state, widget_values=widget_values)
        app._output_editor(checked, invoice, "agent-assisted", initial=original, attention_fields={"invoice_id"}, key_prefix=prefix)
        submit = FakeStreamlit(disposition="Accept", submit=True, session_state=state, widget_values=widget_values)
        reviewed, _ = app._output_editor(submit, invoice, "agent-assisted", initial=original, attention_fields={"invoice_id"}, key_prefix=prefix)
        self.assertEqual(reviewed.fields["invoice_id"].extracted, "NW-1001")
        self.assertEqual(original.fields["invoice_id"].extracted, "WRONG")
        report, _ = validate_workflow_output(invoice, reviewed)
        self.assertNotEqual(report, None)

    def test_agent_review_exposes_only_selected_correction_inputs(self):
        from synthetic_work_economics.experiments.invoice_processing import evaluate_invoice, output_from_evaluation
        invoice = load_practice_invoices()["practice-001"]
        output = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        untouched = FakeStreamlit(preview=True, disposition="Accept", submit=True, session_state={})
        reviewed, _ = app._output_editor(untouched, invoice, "agent-assisted", initial=output, attention_fields=set(), key_prefix="q-routine")
        self.assertIsNotNone(reviewed)
        self.assertTrue(any("Unsubmitted edits are held only in this browser session" in str(args) for level, args in untouched.messages if level == "warning"))
        self.assertNotIn("Invoice total", untouched.labels)
        self.assertEqual(Decimal(str(reviewed.fields["total"].extracted)), Decimal(str(output.fields["total"].extracted)))

        selected = FakeStreamlit(preview=True, disposition="Accept", submit=True, session_state={}, widget_values={"q-correct-id": "NW-1001"})
        corrected, _ = app._output_editor(selected, invoice, "agent-assisted", initial=output, attention_fields={"invoice_id"}, key_prefix="q-correct")
        self.assertIsNotNone(corrected)
        self.assertIn("Invoice identifier", selected.labels)
        self.assertNotIn("Supplier name", selected.labels)

    def test_manual_and_agent_validation_use_the_same_rule_contract(self):
        from synthetic_work_economics.experiments.invoice_processing import evaluate_invoice, output_from_evaluation, validate_workflow_output
        invoice = load_practice_invoices()["practice-002"]
        manual = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        agent = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        manual_report, _ = validate_workflow_output(invoice, manual)
        agent_report, _ = validate_workflow_output(invoice, agent)
        self.assertEqual([(item.name, item.status, item.detail) for item in manual_report.checks], [(item.name, item.status, item.detail) for item in agent_report.checks])

    def test_acceptance_is_blocked_when_lower_candidate_evades_source_po_threshold(self):
        from synthetic_work_economics.experiments.invoice_processing import evaluate_invoice, output_from_evaluation
        invoice = load_practice_invoices()["practice-004"]
        initial = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        reviewed, action, fake, _ = self._submit_after_check(
            invoice, "manual", prefix="po-threshold", initial=initial,
            disposition="Accept", widget_values={
                "po-threshold-qty-0": "1", "po-threshold-price-0": "900.00",
                "po-threshold-amount-0": "900.00", "po-threshold-subtotal": "900.00",
                "po-threshold-tax": "0.00", "po-threshold-total": "900.00",
                "po-threshold-po": "",
            },
        )
        self.assertIsNone(reviewed)
        self.assertIsNone(action)
        self.assertTrue(any(level == "error" and "Accept is blocked" in str(args) for level, args in fake.messages))
        escalated, escalation, _, _ = self._submit_after_check(
            invoice, "manual", prefix="po-threshold-escalate", initial=initial,
            disposition="Escalate", reason="BUSINESS_RULE_CONFLICT", widget_values={
                "po-threshold-escalate-qty-0": "1", "po-threshold-escalate-price-0": "900.00",
                "po-threshold-escalate-amount-0": "900.00", "po-threshold-escalate-subtotal": "900.00",
                "po-threshold-escalate-tax": "0.00", "po-threshold-escalate-total": "900.00",
                "po-threshold-escalate-po": "",
            },
        )
        self.assertIsNotNone(escalated)
        self.assertEqual(escalation, "Escalate", "mandatory failures block unsafe acceptance but retain escalation")

    def test_streamlit_app_test_reviewer_controls_retain_and_score_fabricated_optional_po(self):
        import os
        from tempfile import TemporaryDirectory
        from streamlit.testing.v1 import AppTest
        root = Path(__file__).resolve().parents[1]
        harness = '''
import sys
sys.path.insert(0, __REPO_ROOT__)
sys.path.insert(0, __REPO_ROOT__ + "/src")
import app
import streamlit as st
from synthetic_work_economics.experiments.invoice_processing import load_practice_invoices, load_practice_references, ground_workflow_output, score_workflow_output
invoice = load_practice_invoices()["practice-001"]
initial = app._demo_output(invoice)
reviewed, action = app._output_editor(st, invoice, "manual", initial=initial, key_prefix="po-app-test", attention_fields={"purchase_order_id"})
if reviewed is not None:
    grounding = next(item for item in ground_workflow_output(invoice, reviewed).findings if item.field_name == "purchase_order_id")
    score = score_workflow_output(load_practice_references()[invoice.case_id], reviewed)
    st.success(f"PO={reviewed.fields['purchase_order_id'].validated}; grounding={grounding.status}; outcome={score.outcome.value}; material={','.join(score.material_errors)}")
'''.replace("__REPO_ROOT__", repr(str(root)))
        with TemporaryDirectory() as temp:
            app_file = Path(temp) / "po_app_test.py"
            app_file.write_text(harness)
            with patch.dict(os.environ, {"SWE_PUBLIC_MODE": "1", "SWE_WORKBENCH_DIR": temp}):
                rendered = AppTest.from_file(str(app_file), default_timeout=20).run()
                self.assertFalse(list(rendered.exception))
                rendered.multiselect(key="po-app-test-fields-to-correct").set_value(["purchase_order_id"]).run()
                rendered.text_input(key="po-app-test-po").set_value("PO-FABRICATED").run()
                rendered.button(key="po-app-test-preview").click().run()
                rendered.radio(key="po-app-test-disposition").set_value("Accept").run()
                rendered.button(key="po-app-test-submit").click().run()
                self.assertFalse(list(rendered.exception))
                message = rendered.success[-1].value
                self.assertIn("PO=PO-FABRICATED", message)
                self.assertIn("grounding=unsupported", message)
                self.assertIn("outcome=incorrectly_accepted", message)
                self.assertIn("material=purchase_order_id", message)

    def test_reviewer_can_explicitly_remove_fabricated_optional_po_as_null(self):
        from synthetic_work_economics.experiments.invoice_processing import Decision, evaluate_invoice, ground_workflow_output, output_from_evaluation, load_practice_references, score_workflow_output
        invoice = load_practice_invoices()["practice-001"]
        base = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        fields = dict(base.fields)
        fields["purchase_order_id"] = replace(fields["purchase_order_id"], extracted="PO-FABRICATED", validated="PO-FABRICATED")
        initial = replace(base, fields=fields)
        reviewed, action, _, _ = self._submit_after_check(
            invoice, "agent-assisted", prefix="po-remove", initial=initial,
            disposition="Accept", widget_values={"po-remove-po": ""},
        )
        self.assertEqual(action, Decision.ACCEPT.value)
        self.assertIsNone(reviewed.fields["purchase_order_id"].extracted)
        finding = next(item for item in ground_workflow_output(invoice, reviewed).findings if item.field_name == "purchase_order_id")
        self.assertEqual(finding.status, "not_applicable")
        self.assertEqual(score_workflow_output(load_practice_references()[invoice.case_id], reviewed).outcome.value, "correctly_accepted")

    def test_decision_export_keeps_full_grounding_and_validation_reports(self):
        from synthetic_work_economics.experiments.invoice_processing import ManualWorkflow, evaluate_invoice, output_from_evaluation, new_session
        invoice = load_practice_invoices()["practice-002"]
        output = output_from_evaluation(invoice, "manual", evaluate_invoice(invoice))
        run = ManualWorkflow().process(invoice, output=output, timestamp_utc="2026-12-25T00:00:00Z")
        session = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        fake = FakeStreamlit(session_state={"practice_session_nonce": "evidence", "workflow_sessions": {"practice:evidence:manual": session}})
        with patch.object(app, "_public_mode", return_value=True):
            app._record_run(fake, invoice, run, "practice")
        saved = session.completed[invoice.case_id].output
        self.assertIn("final_grounding", saved)
        self.assertIn("final_validation", saved)
        self.assertTrue(saved["final_grounding"]["findings"])
        self.assertTrue(saved["final_validation"]["checks"])

    def test_manual_and_agent_sessions_do_not_share_completion_state(self):
        from synthetic_work_economics.experiments.invoice_processing import DecisionRecord, new_session, now_utc
        invoice = load_practice_invoices()["practice-001"]
        manual = new_session("practice", list(load_practice_invoices()), workflow_id="manual")
        agent = new_session("practice", list(load_practice_invoices()), workflow_id="agent-assisted")
        manual.record_decision(DecisionRecord(invoice.case_id, "manual", "Accept", now_utc(), {"manual": True}))
        fake = FakeStreamlit(session_state={"practice_session_nonce": "isolated", "workflow_sessions": {"practice:isolated:manual": manual, "practice:isolated:agent-assisted": agent}})
        self.assertIn(invoice.case_id, app._session_for(fake, "practice", "practice:isolated:manual").completed)
        self.assertNotIn(invoice.case_id, app._session_for(fake, "practice", "practice:isolated:agent-assisted").completed)

    def test_review_existing_preserves_provider_record_and_initial_output(self):
        from decimal import Decimal
        from synthetic_work_economics.experiments.invoice_processing import AgentAssistedWorkflow, AgentExecution, WorkflowOutput, FieldState, FieldClassification, Decision
        invoice = load_practice_invoices()["practice-001"]
        initial = WorkflowOutput(invoice.case_id, "agent-assisted", {"invoice_id": FieldState(FieldClassification.REQUIRED, extracted="WRONG")}, (), (), Decision.ESCALATE, "MISSING_REQUIRED_FIELD")
        record = object()
        first = AgentAssistedWorkflow(type("E", (), {"execute": lambda self, invoice, attempt: AgentExecution(initial, record, None)})()).process(invoice, timestamp_utc="2026-12-24T00:00:00Z")
        reviewed = WorkflowOutput(invoice.case_id, "agent-assisted", initial.fields, (), (), Decision.ESCALATE, "MISSING_REQUIRED_FIELD")
        final = AgentAssistedWorkflow(type("E", (), {})()).review_existing(invoice, first, reviewed, timestamp_utc="2026-12-24T00:00:01Z", human_effort_ms=Decimal("250"))
        self.assertIs(final.initial_output, initial)
        self.assertEqual(final.execution_records, (record,))
        self.assertEqual(final.events[-1].event_type, "case_completed")
        self.assertEqual(next(event for event in final.events if event.event_type == "human_verification").active_human_effort_ms, Decimal("250"))

    def test_scoring_separates_initial_extraction_from_final_review(self):
        from synthetic_work_economics.experiments.invoice_processing import AgentAssistedWorkflow, AgentExecution, WorkflowOutput, FieldState, FieldClassification, Decision, score_workflow_output, load_practice_references
        invoice = load_practice_invoices()["practice-001"]
        initial = WorkflowOutput(invoice.case_id, "agent-assisted", {"invoice_id": FieldState(FieldClassification.REQUIRED, extracted="WRONG")}, (), (), Decision.ESCALATE, "MISSING_REQUIRED_FIELD")
        first = AgentAssistedWorkflow(type("E", (), {"execute": lambda self, invoice, attempt: AgentExecution(initial)})()).process(invoice, timestamp_utc="2026-12-24T00:00:00Z")
        corrected = WorkflowOutput(invoice.case_id, "agent-assisted", {"invoice_id": FieldState(FieldClassification.REQUIRED, extracted="NW-1001", validated="NW-1001")}, (), (), Decision.ESCALATE, "MISSING_REQUIRED_FIELD")
        final = AgentAssistedWorkflow(type("E", (), {})()).review_existing(invoice, first, corrected, timestamp_utc="2026-12-24T00:00:01Z")
        score = score_workflow_output(load_practice_references()[invoice.case_id], final.output, workflow_id="agent-assisted")
        self.assertLess(score.extraction_accuracy, score.final_field_accuracy)
        self.assertTrue(score.verification_effectiveness.extraction_error_corrected)
        self.assertEqual(next(transition for name, transition in score.verification_effectiveness.correction_transitions if name == "invoice_id"), "successfully_corrected")

    def test_verification_effectiveness_distinguishes_preserved_corrected_and_reviewer_errors(self):
        from dataclasses import replace
        from synthetic_work_economics.experiments.invoice_processing import (
            Applicability, Decision, FieldClassification, FieldState, WorkflowOutput,
            evaluate_invoice, output_from_evaluation, load_practice_references, score_workflow_output,
        )
        invoice = load_practice_invoices()["practice-001"]
        reference = load_practice_references()[invoice.case_id]
        base = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        expected = reference.expected_source_values["invoice_id"]

        def scored(value, *, initial=None, reviewer=False, identified=None):
            if initial is None:
                initial = value
            fields = dict(base.fields)
            fields["invoice_id"] = FieldState(FieldClassification.REQUIRED, Applicability.APPLICABLE, extracted=initial, validated=value, reviewer_modified=value if reviewer else None, reviewer_modified_set=reviewer)
            evidence = {} if identified is None else {"reviewer_identified_fields": identified}
            output = replace(base, fields=fields, required_escalation_fields=evidence)
            return score_workflow_output(reference, output, workflow_id="agent-assisted")

        preserved = scored(expected)
        self.assertEqual(next(t for name, t in preserved.verification_effectiveness.correction_transitions if name == "invoice_id"), "correctly_preserved")
        corrected = scored(expected, initial="wrong", reviewer=True, identified=["invoice_id"])
        self.assertTrue(corrected.verification_effectiveness.extraction_error_corrected)
        self.assertTrue(corrected.verification_effectiveness.affected_field_identified)
        unattributed = scored(expected, initial="wrong", reviewer=False)
        self.assertFalse(unattributed.verification_effectiveness.extraction_error_corrected)
        self.assertEqual(next(t for name, t in unattributed.verification_effectiveness.correction_transitions if name == "invoice_id"), "unattributed_correction")
        introduced = scored("wrong", initial=expected, reviewer=True)
        self.assertFalse(introduced.verification_effectiveness.extraction_error_corrected)
        self.assertIsNone(introduced.verification_effectiveness.affected_field_identified)
        self.assertEqual(next(t for name, t in introduced.verification_effectiveness.correction_transitions if name == "invoice_id"), "reviewer_introduced_error")
        unresolved = scored("wrong", initial="wrong")
        self.assertEqual(next(t for name, t in unresolved.verification_effectiveness.correction_transitions if name == "invoice_id"), "unresolved_error")
        unsuccessful = scored("different", initial="wrong", reviewer=True)
        self.assertEqual(next(t for name, t in unsuccessful.verification_effectiveness.correction_transitions if name == "invoice_id"), "unsuccessful_correction")

    def test_unchanged_practice_002_output_survives_reviewer_form(self):
        from synthetic_work_economics.experiments.invoice_processing import evaluate_invoice, output_from_evaluation, load_practice_references, score_workflow_output
        invoice = load_practice_invoices()["practice-002"]
        initial = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        reviewed, action, fake, _ = self._submit_after_check(invoice, "agent-assisted", initial=initial, prefix="practice-002")
        self.assertEqual(action, "Accept")
        self.assertEqual(str(reviewed.fields["line_items[0].ordered_quantity"].validated), str(initial.fields["line_items[0].ordered_quantity"].validated))
        self.assertEqual(str(reviewed.fields["line_items[0].shipment_quantity"].validated), str(initial.fields["line_items[0].shipment_quantity"].validated))
        self.assertIsInstance(reviewed.fields["supporting_documents"].validated, list)
        self.assertEqual(reviewed.validation_results, initial.validation_results)
        score = score_workflow_output(load_practice_references()[invoice.case_id], reviewed, workflow_id="agent-assisted")
        self.assertEqual(score.outcome.value, "correctly_accepted")

    def test_persistent_escalation_selection_requires_reason_then_submits(self):
        invoice = load_practice_invoices()["practice-003"]
        pending = FakeStreamlit(disposition="Escalate", submit=False, reason="ARITHMETIC_DISCREPANCY")
        output, action = app._output_editor(pending, invoice, "manual", key_prefix="escalation")
        self.assertIsNone(output)
        self.assertIsNone(action)
        output, action, _, _ = self._submit_after_check(invoice, "manual", prefix="escalation", disposition="Escalate", reason="ARITHMETIC_DISCREPANCY")
        self.assertEqual(action, "Escalate")
        self.assertEqual(output.primary_escalation_reason.value, "ARITHMETIC_DISCREPANCY")

    def test_reviewer_can_replace_and_remove_secondary_reasons(self):
        from synthetic_work_economics.experiments.invoice_processing import Decision, EscalationReason, FieldState, FieldClassification, WorkflowOutput
        invoice = load_practice_invoices()["practice-003"]
        initial = WorkflowOutput(invoice.case_id, "agent-assisted", {"invoice_id": FieldState(FieldClassification.REQUIRED, extracted="SI-3003")}, (), (), Decision.ESCALATE, EscalationReason.MISSING_REQUIRED_FIELD, (EscalationReason.FIELD_MISMATCH, EscalationReason.MISSING_DOCUMENTATION))
        reviewed, action, fake, _ = self._submit_after_check(invoice, "agent-assisted", initial=initial, prefix="secondary-edit", disposition="Escalate", reason="ARITHMETIC_DISCREPANCY", secondary=[])
        self.assertEqual(action, "Escalate")
        self.assertEqual(reviewed.primary_escalation_reason, EscalationReason.ARITHMETIC_DISCREPANCY)
        self.assertEqual(reviewed.secondary_escalation_reasons, ())
        self.assertEqual(initial.primary_escalation_reason, EscalationReason.MISSING_REQUIRED_FIELD)
        self.assertEqual(initial.secondary_escalation_reasons, (EscalationReason.FIELD_MISMATCH, EscalationReason.MISSING_DOCUMENTATION))

    def test_accept_clears_all_escalation_reasons(self):
        from synthetic_work_economics.experiments.invoice_processing import Decision, EscalationReason, evaluate_invoice, output_from_evaluation
        invoice = load_practice_invoices()["practice-001"]
        correct = output_from_evaluation(invoice, "agent-assisted", evaluate_invoice(invoice))
        initial = correct.__class__(correct.case_id, correct.workflow_id, correct.fields, correct.validation_results, correct.discrepancy_indicators, Decision.ESCALATE, EscalationReason.MISSING_REQUIRED_FIELD, (EscalationReason.FIELD_MISMATCH,))
        reviewed, _, _, _ = self._submit_after_check(invoice, "agent-assisted", initial=initial, prefix="accept-clear")
        self.assertEqual(reviewed.decision, Decision.ACCEPT)
        self.assertIsNone(reviewed.primary_escalation_reason)
        self.assertEqual(reviewed.secondary_escalation_reasons, ())

    def test_model_discovery_uses_provider_and_public_allow_list(self):
        from synthetic_work_economics.models import ModelIdentity
        class Provider:
            def list_models(self):
                return [ModelIdentity("ollama", "llama3", digest="sha-a"), ModelIdentity("ollama", "qwen", digest="sha-b")]
        models = app._discover_models(Provider())
        self.assertEqual([model.model_name for model in models], ["llama3", "qwen"])
        self.assertEqual([model.model_name for model in app._discover_models(Provider(), allowed_models={"qwen"})], ["qwen"])

    def test_incomplete_agent_output_stays_missing_until_reviewer_enters_it(self):
        from synthetic_work_economics.experiments.invoice_processing import WorkflowOutput, FieldState, FieldClassification, Decision, load_practice_references, score_workflow_output
        invoice = load_practice_invoices()["practice-003"]
        initial = WorkflowOutput(invoice.case_id, "agent-assisted", {"invoice_id": FieldState(FieldClassification.REQUIRED, extracted="SI-3003")}, (), (), Decision.ESCALATE, "MISSING_REQUIRED_FIELD")
        score = score_workflow_output(load_practice_references()[invoice.case_id], initial, workflow_id="agent-assisted")
        self.assertLess(score.extraction_accuracy, Decimal("1"))
        reviewed, _, _, _ = self._submit_after_check(invoice, "agent-assisted", initial=initial, prefix="incomplete", disposition="Escalate", reason="MISSING_REQUIRED_FIELD")
        self.assertIsNone(reviewed.fields["supplier.name"].extracted)

    def test_demonstration_has_fixed_practice_output_for_each_case(self):
        from synthetic_work_economics.experiments.invoice_processing import load_practice_references, score_workflow_output
        expected_outcomes = {"practice-001": "correctly_accepted", "practice-002": "correctly_accepted", "practice-003": "correctly_escalated", "practice-004": "correctly_escalated"}
        references = load_practice_references()
        for invoice in load_practice_invoices().values():
            output = app._demo_output(invoice)
            self.assertEqual(output.workflow_id, "agent-assisted")
            self.assertEqual(output.case_id, invoice.case_id)
            self.assertIsNotNone(output.decision)
            self.assertEqual(score_workflow_output(references[invoice.case_id], output, workflow_id="agent-assisted").outcome.value, expected_outcomes[invoice.case_id])
        from synthetic_work_economics.experiments.invoice_processing import ground_workflow_output, validate_workflow_output
        invoice = load_practice_invoices()["practice-002"]
        output = app._demo_output(invoice)
        self.assertEqual(output.fields["line_items[0].item_id"].extracted, "paper")
        item_id_finding = next(item for item in ground_workflow_output(invoice, output).findings if item.field_name == "line_items[0].item_id")
        self.assertEqual(item_id_finding.status, "supported")
        report, _ = validate_workflow_output(invoice, output)
        self.assertFalse(report.deterministic_unsafe_to_accept)


def test_evaluation_decision_table_formats_structured_values_without_mutating_persisted_configuration(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle import (
        EvaluationLifecycle, RESEARCH_DECISIONS,
    )

    evaluations = tmp_path / "isolated-evaluation"
    workbench = tmp_path / "isolated-workbench"
    monkeypatch.setenv("SWE_EVALUATION_DIR", str(evaluations))
    monkeypatch.setenv("SWE_WORKBENCH_DIR", str(workbench))
    monkeypatch.setenv("SWE_PUBLIC_MODE", "0")
    monkeypatch.setenv("SWE_DEMONSTRATION_ONLY", "0")
    monkeypatch.setenv("SWE_OLLAMA_BASE_URL", "http://127.0.0.1:1")

    store = app.EvaluationStore(evaluations)
    record = EvaluationLifecycle.new("isolated-display-fixture")
    store.create(record)
    original = {
        "timeout_seconds": 180,
        "temperature": 0,
        "seed": None,
        "enabled": False,
        "nested": {"ratio": 0.125, "optional": None},
    }
    record.approve_decision(
        "request_and_runtime_configuration", actor="fixture researcher", approved=True,
        rationale="UI serialization regression fixture", evidence_locator="test fixture only",
        approved_value=original,
    )
    store.save(record)

    # A new store instance models application restart and reads only this test's directory.
    restored = app.EvaluationStore(evaluations).load(record.run_id)
    assert restored.approvals["request_and_runtime_configuration"]["approved_value"] == original
    assert type(restored.approvals["request_and_runtime_configuration"]["approved_value"]["timeout_seconds"]) is int
    assert restored.approvals["request_and_runtime_configuration"]["approved_value"]["seed"] is None

    rendered = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
    rendered.button(key="overview-open-evaluation-locked").click().run()
    assert not list(rendered.exception), [item.value for item in rendered.exception]
    decisions = next(table.value for table in rendered.dataframe if "Approved value" in table.value.columns)
    row = decisions.loc[decisions["Decision"] == "Request And Runtime Configuration"].iloc[0]
    assert row["Approved value"] == json.dumps(original, ensure_ascii=False, sort_keys=True)
    assert row["Status"] == "Approved"
    assert (decisions["Status"] == "Pending").any()

    rendered.run()
    decisions_after_rerun = next(table.value for table in rendered.dataframe if "Approved value" in table.value.columns)
    restored_row = decisions_after_rerun.loc[
        decisions_after_rerun["Decision"] == "Request And Runtime Configuration"
    ].iloc[0]
    assert restored_row["Approved value"] == row["Approved value"]
    restored_again = app.EvaluationStore(evaluations).load(record.run_id)
    raw_value = restored_again.approvals["request_and_runtime_configuration"]["approved_value"]
    # Configuration review reads this structured mapping; display formatting is isolated to table rows.
    assert isinstance(raw_value, dict)
    assert raw_value["timeout_seconds"] == 180 and raw_value["nested"]["ratio"] == 0.125
    assert raw_value["enabled"] is False and raw_value["nested"]["optional"] is None

    completed = EvaluationLifecycle.new("completed-display-fixture")
    for decision in RESEARCH_DECISIONS:
        completed.approve_decision(
            decision, actor="fixture researcher", approved=True,
            rationale="display branch fixture", evidence_locator="test fixture only",
            approved_value=original if decision == "request_and_runtime_configuration" else None,
        )
    completed_rows = app._research_decision_display_rows(completed, development_ui_run=False)
    completed_row = next(item for item in completed_rows if item["Decision"] == "Request And Runtime Configuration")
    assert completed_row["Approved value"] == json.dumps(original, ensure_ascii=False, sort_keys=True)
    assert all(isinstance(value, str) for row in completed_rows for value in row.values())


def test_evaluation_approval_editor_restores_saved_fields_across_navigation_and_restart(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle import EvaluationLifecycle

    evaluations = tmp_path / "isolated-approval-editor"
    monkeypatch.setenv("SWE_EVALUATION_DIR", str(evaluations))
    monkeypatch.setenv("SWE_WORKBENCH_DIR", str(tmp_path / "isolated-workbench"))
    monkeypatch.setenv("SWE_PUBLIC_MODE", "0")
    monkeypatch.setenv("SWE_DEMONSTRATION_ONLY", "0")
    monkeypatch.setenv("SWE_OLLAMA_BASE_URL", "http://127.0.0.1:1")

    store = app.EvaluationStore(evaluations)
    record = EvaluationLifecycle.new("isolated-approval-restoration-fixture")
    store.create(record)
    decision = "request_and_runtime_configuration"
    structured = {"timeout_seconds": 180, "seed": 0, "context_window": None, "temperature": 0}
    key = lambda name: f"evaluation-{name}-{record.run_id}-{decision}"
    rendered = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
    rendered.button(key="overview-open-evaluation-locked").click().run()
    assert not any("Unsaved decision draft" in item.value for item in rendered.caption)
    rendered.selectbox(key=f"evaluation-decision-{record.run_id}").set_value(decision).run()
    rendered.selectbox(key=key("verdict")).set_value("Approve").run()
    rendered.text_input(key=key("actor")).set_value("Researcher Fixture").run()
    rendered.text_area(key=key("rationale")).set_value("Approved timeout and explicit zero seed for this test.").run()
    rendered.text_input(key=key("evidence")).set_value("isolated evidence locator").run()
    rendered.text_area(key=key("approved-value")).set_value(json.dumps(structured)).run()
    assert any("Unsaved decision draft" in item.value for item in rendered.caption)
    rendered.button(key=f"evaluation-save-decision-{record.run_id}-{decision}").click().run()
    assert not list(rendered.exception), [item.value for item in rendered.exception]
    saved = app.EvaluationStore(evaluations).load(record.run_id).approvals[decision]
    assert saved["approved"] is True
    assert saved["actor"] == "Researcher Fixture"
    assert saved["rationale"] == "Approved timeout and explicit zero seed for this test."
    assert saved["evidence_locator"] == "isolated evidence locator"
    assert saved["approved_value"] == structured
    assert saved["recorded_at_utc"]
    assert any("Decision saved and restored" in item.value for item in rendered.success)

    # Leave the workspace, return, and switch away and back to the same decision.
    rendered.radio(key="workspace-mode").set_value("Overview").run()
    rendered.button(key="overview-open-evaluation-locked").click().run()
    rendered.selectbox(key=f"evaluation-decision-{record.run_id}").set_value("population_and_design").run()
    rendered.selectbox(key=f"evaluation-decision-{record.run_id}").set_value(decision).run()
    assert rendered.text_input(key=key("actor")).value == "Researcher Fixture"
    assert rendered.text_area(key=key("rationale")).value == "Approved timeout and explicit zero seed for this test."
    assert rendered.text_input(key=key("evidence")).value == "isolated evidence locator"
    assert json.loads(rendered.text_area(key=key("approved-value")).value) == structured

    # Edits are presented as unsaved and clearing a saved value requires explicit confirmation.
    rendered.text_area(key=key("rationale")).set_value("Uncommitted edit").run()
    assert any("Unsaved edits are present" in item.value for item in rendered.caption)
    rendered.text_area(key=key("approved-value")).set_value("").run()
    assert rendered.button(key=f"evaluation-save-decision-{record.run_id}-{decision}").disabled
    assert not rendered.checkbox(key=f"evaluation-clear-value-confirm-{record.run_id}-{decision}").value
    assert app.EvaluationStore(evaluations).load(record.run_id).approvals[decision] == saved

    # A new AppTest instance has fresh widget state and restores from disk like an application restart.
    restarted = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=30).run()
    restarted.button(key="overview-open-evaluation-locked").click().run()
    restarted.selectbox(key=f"evaluation-decision-{record.run_id}").set_value(decision).run()
    assert restarted.text_input(key=key("actor")).value == "Researcher Fixture"
    assert restarted.text_area(key=key("rationale")).value == saved["rationale"]
    assert restarted.text_input(key=key("evidence")).value == saved["evidence_locator"]
    assert json.loads(restarted.text_area(key=key("approved-value")).value) == structured

    # Storage errors must never be presented as a successful save.
    other_decision = "economic_cost_assumptions"
    restarted.selectbox(key=f"evaluation-decision-{record.run_id}").set_value(other_decision).run()
    restarted.selectbox(key=f"evaluation-verdict-{record.run_id}-{other_decision}").set_value("Approve").run()
    restarted.text_input(key=f"evaluation-actor-{record.run_id}-{other_decision}").set_value("Researcher Fixture").run()
    restarted.text_area(key=f"evaluation-rationale-{record.run_id}-{other_decision}").set_value("Failure path fixture").run()
    restarted.text_input(key=f"evaluation-evidence-{record.run_id}-{other_decision}").set_value("isolated failure locator").run()
    original_transition = app.EvaluationCoordinator.transition
    def fail_save(self, *args, **kwargs):
        raise OSError("isolated storage failure")
    monkeypatch.setattr(app.EvaluationCoordinator, "transition", fail_save)
    restarted.button(key=f"evaluation-save-decision-{record.run_id}-{other_decision}").click().run()
    monkeypatch.setattr(app.EvaluationCoordinator, "transition", original_transition)
    assert any("Decision was not saved: isolated storage failure" in item.value for item in restarted.error)
    assert not any("Decision saved and restored" in item.value for item in restarted.success)
    assert other_decision not in app.EvaluationStore(evaluations).load(record.run_id).approvals


if __name__ == "__main__": unittest.main()
