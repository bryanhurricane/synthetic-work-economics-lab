from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from synthetic_work_economics.experiments.invoice_processing import (
    DecisionRecord, ExecutionAttemptRecord, WorkbenchStore, new_session, now_utc,
)
from synthetic_work_economics.experiments.invoice_processing.workbench import SessionConflictError


def _saved_empty(store: WorkbenchStore, *, case_id: str = "practice-001", workflow: str = "manual", mode: str = "practice"):
    session = new_session(mode, [case_id], workflow_id=workflow)
    store.save(session)
    return session


def _saved_completed(store: WorkbenchStore, status: str):
    session = new_session("practice", ["practice-001"], workflow_id="manual")
    session.record_decision(DecisionRecord("practice-001", "manual", "Accept", now_utc(), {"outcome": status, "terminal_status": "technical_failure" if status == "technical_failure" else "completed"}))
    store.save(session)
    return session


def test_delete_empty_and_abandoned_incomplete_practice_sessions():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        empty = _saved_empty(store)
        abandoned = new_session("practice", ["practice-001", "practice-002"], workflow_id="agent-assisted")
        abandoned.record_attempt(ExecutionAttemptRecord(
            "attempt-a", "practice-001", 1, "local-model", "digest-a", {}, "error", "timeout", now_utc(),
            {"source_invoice": {"case_id": "practice-001"}, "raw_response": None},
        ))
        store.save(abandoned)
        assert store.deletion_eligibility(empty.session_id).eligible
        result = store.delete_incomplete_practice_session(empty.session_id)
        assert result.deleted
        assert not (Path(directory) / f"{empty.session_id}.json").exists()
        assert store.deletion_eligibility(abandoned.session_id).eligible
        assert store.delete_incomplete_practice_session(abandoned.session_id).deleted


@pytest.mark.parametrize("outcome", ["correctly_accepted", "incorrectly_accepted", "technical_failure"])
def test_all_completed_sessions_are_protected_regardless_of_outcome(outcome):
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_completed(store, outcome)
        eligibility = store.deletion_eligibility(session.session_id)
        assert not eligibility.eligible
        assert eligibility.reason == "Completed session protected."
        assert not store.delete_incomplete_practice_session(session.session_id).deleted


@pytest.mark.parametrize("kind", ["review", "inference", "recovery"])
def test_active_review_inference_and_recovery_protect_session(kind):
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = new_session("practice", ["practice-001"], workflow_id="agent-assisted")
        if kind == "review":
            session.checkpoint_review_interval("review-1", "practice-001", "active", "100", now_utc(), "100")
        else:
            session.begin_operation(f"{kind}-1", "practice-001", kind, now_utc())
        if kind != "review":
            with pytest.raises(ValueError, match="active"):
                session.record_decision(DecisionRecord("practice-001", "agent-assisted", "Accept", now_utc(), {}))
        store.save(session)
        eligibility = store.deletion_eligibility(session.session_id)
        assert not eligibility.eligible
        assert not store.delete_incomplete_practice_session(session.session_id).deleted


def test_evaluation_and_protected_research_records_are_not_deletable():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        evaluation = _saved_empty(store, mode="evaluation")
        protected = new_session("practice", ["practice-001"], workflow_id="manual")
        protected.settings["protected_research_artifact"] = True
        store.save(protected)
        assert not store.deletion_eligibility(evaluation.session_id).eligible
        assert not store.deletion_eligibility(protected.session_id).eligible


def test_invalid_ambiguous_and_unverifiable_session_records_are_not_deletable():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        with pytest.raises(ValueError, match="unsafe"):
            store.deletion_eligibility("../../outside")
        mismatched = new_session("practice", ["practice-001"], workflow_id="manual")
        payload = asdict(mismatched)
        requested_id = mismatched.session_id
        payload["session_id"] = "session-other"
        (Path(directory) / f"{requested_id}.json").write_text(json.dumps(payload), encoding="utf-8")
        assert not store.deletion_eligibility(requested_id).eligible

    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = new_session("practice", ["practice-001", "practice-002"], workflow_id="agent-assisted")
        session.record_attempt(ExecutionAttemptRecord("attempt-a", "practice-001", 1, "model", None, {}, "error", "timeout", now_utc(), {"source_invoice": {"case_id": "practice-001"}}))
        path = store.save(session)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["execution_attempts"]["practice-001"][0]["failure_reason"] = "changed"
        path.write_text(json.dumps(data), encoding="utf-8")
        assert not store.deletion_eligibility(session.session_id).eligible
        assert not store.delete_incomplete_practice_session(session.session_id).deleted


def test_session_symlink_paths_are_never_deleted():
    with TemporaryDirectory() as directory, TemporaryDirectory() as outside:
        store = WorkbenchStore(directory)
        external_record = Path(outside) / "preserve.json"
        external_record.write_text("protected researcher data", encoding="utf-8")
        session_id = "session-linked"
        (Path(directory) / f"{session_id}.json").symlink_to(external_record)
        eligibility = store.deletion_eligibility(session_id)
        result = store.delete_incomplete_practice_session(session_id)
        assert not eligibility.eligible
        assert not result.deleted
        assert external_record.read_text(encoding="utf-8") == "protected researcher data"


def test_deletion_rechecks_completion_and_stale_session_cannot_recreate_deleted_file():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_empty(store)
        stale = store.load(session.session_id)
        assert store.deletion_eligibility(session.session_id).eligible
        stale.record_decision(DecisionRecord("practice-001", "manual", "Accept", now_utc(), {"terminal_status": "completed"}))
        store.save(stale)
        assert not store.delete_incomplete_practice_session(session.session_id).deleted

    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_empty(store)
        stale = store.load(session.session_id)
        assert store.delete_incomplete_practice_session(session.session_id).deleted
        stale.settings["stale"] = True
        with pytest.raises(SessionConflictError):
            store.save(stale)
        assert not (Path(directory) / f"{session.session_id}.json").exists()


def test_legacy_revision_zero_stale_write_is_blocked_across_store_restart_and_new_creation_works():
    with TemporaryDirectory() as directory:
        first_store = WorkbenchStore(directory)
        legacy = new_session("practice", ["practice-001"], workflow_id="manual")
        legacy_payload = asdict(legacy)
        legacy_payload.pop("storage_revision")
        path = Path(directory) / f"{legacy.session_id}.json"
        path.write_text(json.dumps(legacy_payload), encoding="utf-8")
        stale = first_store.load(legacy.session_id)
        assert stale.storage_revision == 0
        assert first_store.deletion_eligibility(legacy.session_id).eligible
        assert first_store.delete_incomplete_practice_session(legacy.session_id).deleted

        restarted_store = WorkbenchStore(directory)
        with pytest.raises(SessionConflictError, match="deletion marker"):
            restarted_store.save(stale)
        assert not path.exists()
        assert list(Path(directory).glob(f".deleted-{legacy.session_id}.json"))

        fresh = new_session("practice", ["practice-001"], workflow_id="manual")
        assert WorkbenchStore(directory).save(fresh).exists()


def test_concurrent_session_completion_and_deletion_cannot_both_succeed():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_empty(store)
        ready = Barrier(2)

        def complete_session():
            candidate = WorkbenchStore(directory).load(session.session_id)
            candidate.record_decision(DecisionRecord("practice-001", "manual", "Accept", now_utc(), {"terminal_status": "completed"}))
            ready.wait()
            try:
                WorkbenchStore(directory).save(candidate)
                return "completed"
            except SessionConflictError:
                return "stale"

        def delete_session():
            ready.wait()
            return WorkbenchStore(directory).delete_incomplete_practice_session(session.session_id).deleted

        with ThreadPoolExecutor(max_workers=2) as pool:
            completion = pool.submit(complete_session)
            deletion = pool.submit(delete_session)
            completion_result = completion.result()
            deletion_result = deletion.result()

        persisted = Path(directory) / f"{session.session_id}.json"
        if deletion_result:
            assert completion_result == "stale"
            assert not persisted.exists()
        else:
            assert completion_result == "completed"
            assert WorkbenchStore(directory).load(session.session_id).completed


@pytest.mark.parametrize("mutation", [
    "null_attempt_collection", "wrong_attempt_collection", "malformed_attempt_record",
    "wrong_completed_collection", "malformed_completed_record", "null_review_intervals",
    "malformed_review_interval", "malformed_active_operation", "mismatched_session_identity",
])
def test_malformed_persisted_session_shapes_are_protected_and_preserved(mutation):
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = new_session("practice", ["practice-001", "practice-002"], workflow_id="agent-assisted")
        payload = asdict(session)
        if mutation == "null_attempt_collection":
            payload["execution_attempts"] = {"practice-001": None}
        elif mutation == "wrong_attempt_collection":
            payload["execution_attempts"] = {"practice-001": {"attempt": "not a list"}}
        elif mutation == "malformed_attempt_record":
            payload["execution_attempts"] = {"practice-001": [None]}
        elif mutation == "wrong_completed_collection":
            payload["completed"] = []
        elif mutation == "malformed_completed_record":
            payload["completed"] = {"practice-001": {"case_id": "practice-001"}}
        elif mutation == "null_review_intervals":
            payload["review_intervals"] = {"practice-001": None}
        elif mutation == "malformed_review_interval":
            payload["review_intervals"] = {"practice-001": [None]}
        elif mutation == "malformed_active_operation":
            payload["active_operations"] = {"op-1": None}
        elif mutation == "mismatched_session_identity":
            payload["session_id"] = "session-other"
        path = Path(directory) / f"{session.session_id}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        original = path.read_bytes()

        eligibility = store.deletion_eligibility(session.session_id)
        result = store.delete_incomplete_practice_session(session.session_id)
        assert not eligibility.eligible
        assert not result.deleted
        assert path.read_bytes() == original


def test_deletion_only_removes_selected_file_and_filesystem_or_lock_failures_are_handled():
    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        selected = _saved_empty(store)
        retained = _saved_empty(store, case_id="practice-002")
        retained_path = Path(directory) / f"{retained.session_id}.json"
        before = retained_path.read_bytes()
        assert store.delete_incomplete_practice_session(selected.session_id).deleted
        assert retained_path.read_bytes() == before

    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_empty(store)
        with patch("synthetic_work_economics.experiments.invoice_processing.workbench._exclusive_session_lock", side_effect=OSError("lock denied")):
            eligibility = store.deletion_eligibility(session.session_id)
            failed = store.delete_incomplete_practice_session(session.session_id)
        assert not eligibility.eligible
        assert not failed.deleted
        assert "lock" in failed.reason.lower()
        assert (Path(directory) / f"{session.session_id}.json").exists()


def test_deleted_workflow_cleanup_preserves_sibling_workflow_state():
    import app

    manual = new_session("practice", ["practice-001"], workflow_id="manual")
    agent = new_session("practice", ["practice-001"], workflow_id="agent-assisted")
    state = {
        "workflow_sessions": {"practice:nonce:manual": manual, "practice:nonce:agent-assisted": agent},
        "practice-nonce-manual-practice-001-edit": "manual draft",
        "practice-nonce-practice-001-agent-run-record": "agent evidence",
        "timer-practice-nonce-manual-practice-001": {"started": None},
        "timer-practice-nonce-agent-review-practice-001": {"started": None},
        "active_timer_key": "timer-practice-nonce-manual-practice-001",
    }
    app._clear_deleted_session_ui_state(SimpleNamespace(session_state=state), manual.session_id)
    assert "practice:nonce:manual" not in state["workflow_sessions"]
    assert state["workflow_sessions"]["practice:nonce:agent-assisted"] is agent
    assert "practice-nonce-manual-practice-001-edit" not in state
    assert "practice-nonce-practice-001-agent-run-record" in state
    assert "timer-practice-nonce-agent-review-practice-001" in state
    assert state["active_timer_key"] is None

    with TemporaryDirectory() as directory:
        store = WorkbenchStore(directory)
        session = _saved_empty(store)
        with patch.object(Path, "unlink", side_effect=PermissionError("read-only")):
            failed = store.delete_incomplete_practice_session(session.session_id)
        assert not failed.deleted
        assert "retained" in failed.reason.lower()
        assert (Path(directory) / f"{session.session_id}.json").exists()


def test_results_confirmation_cancel_and_delete_refresh_calculator_and_empty_state():
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    with TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        store = WorkbenchStore(directory)
        delete_me = _saved_empty(store)
        keep = _saved_empty(store, case_id="practice-002")
        protected = _saved_completed(store, "correctly_accepted")
        retained_path = Path(directory) / f"{keep.session_id}.json"
        retained_bytes = retained_path.read_bytes()
        at = AppTest.from_file(str(app_path), default_timeout=20).run()
        at.radio(key="workspace-mode").set_value("Results").run()
        at.selectbox(key="practice-session-filter").set_value("Completed sessions").run()
        protected_delete = next(item for item in at.button if item.key == f"delete-practice-{protected.session_id}")
        assert protected_delete.disabled
        at.selectbox(key="practice-session-filter").set_value("Incomplete sessions").run()
        delete_button = next(item for item in at.button if item.key == f"delete-practice-{delete_me.session_id}")
        delete_button.click().run()
        assert (Path(directory) / f"{delete_me.session_id}.json").exists()
        at.button(key="cancel-practice-session-delete").click().run()
        assert (Path(directory) / f"{delete_me.session_id}.json").exists()
        assert retained_path.read_bytes() == retained_bytes

        at.button(key=f"delete-practice-{delete_me.session_id}").click().run()
        at.button(key="confirm-practice-session-delete").click().run()
        assert not (Path(directory) / f"{delete_me.session_id}.json").exists()
        assert retained_path.read_bytes() == retained_bytes
        assert any("Deleted incomplete practice session" in item.value for item in at.success)
        at.radio(key="workspace-mode").set_value("Economics Calculator").run()
        at.radio(key="calculator-mode").set_value("Recorded practice session").run()
        session_selector = at.selectbox(key="calculator-session-select")
        assert delete_me.session_id not in str(session_selector.options)
        assert keep.session_id.rsplit("-", 1)[-1][:8] in str(session_selector.options)

    with TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        at = AppTest.from_file(str(app_path), default_timeout=20).run()
        at.radio(key="workspace-mode").set_value("Results").run()
        assert any("No saved sessions yet" in item.value for item in at.info)
        assert any("No practice sessions match this filter" in item.value for item in at.info)


def test_results_names_and_preserves_unreadable_session_records():
    from streamlit.testing.v1 import AppTest

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    with TemporaryDirectory() as directory, patch.dict("os.environ", {"SWE_WORKBENCH_DIR": directory, "SWE_PUBLIC_MODE": "0", "SWE_OLLAMA_BASE_URL": "http://127.0.0.1:1"}):
        session = new_session("practice", ["practice-001"], workflow_id="agent-assisted")
        payload = asdict(session)
        payload["execution_attempts"] = {"practice-001": None}
        path = Path(directory) / f"{session.session_id}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        original = path.read_bytes()
        at = AppTest.from_file(str(app_path), default_timeout=20).run()
        at.radio(key="workspace-mode").set_value("Results").run()
        assert not list(at.exception)
        assert any(session.session_id in item.value and "protected from deletion" in item.value for item in at.warning)
        assert path.read_bytes() == original
