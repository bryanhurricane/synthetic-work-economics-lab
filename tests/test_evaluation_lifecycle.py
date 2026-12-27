"""Lifecycle integration checks use only authored development fixtures."""

from __future__ import annotations

import json
import os
import stat

import pytest

from test_evaluation_generation import _development_recipes
from synthetic_work_economics.experiments.invoice_processing.evaluation_generation import (
    generate_authorized_population,
    generate_development_fixture_population,
)
from synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle import (
    EvaluationLifecycle,
    EvaluationStore,
    LifecycleError,
    LifecycleStage,
    RESEARCH_DECISIONS,
)


def _configuration():
    return {
        "repository": {"commit": "a" * 40, "working_tree_clean": True},
        "application": {"version": "dev"},
        "dependencies": {"lock_sha256": "b" * 64, "versions": {"python": "3.x"}},
        "workflow": {"version": "dev"},
        "business_rules": {"version": "dev"},
        "field_registry": {"version": "dev"},
        "schemas": {"version": "dev"},
        "prompt": {"sha256": "c" * 64},
        "scoring": {"version": "dev"},
        "behavioral_materiality": {"version": "approved-fixture"},
        "financial_exposure": {"version": "approved-fixture"},
        "matching": {"status": "researcher_approved", "version": "approved-fixture"},
        "generation": {"version": "dev"},
        "allocation": {"version": "dev"},
        "model": {"identifier": "development-model", "digest": "model-digest", "quantization": "fixture", "parameter_size": "fixture", "approved_replacement_digests": []},
        "runtime": {"name": "fixture-runtime", "version": "dev"},
        "requested_inference_settings": {"temperature": 0, "num_predict": 1, "timeout_seconds": 1, "context_window": None, "seed": None},
        "runtime_confirmed_settings": {"status": "unavailable", "settings": None},
        "retry_policy": {"max_attempts": 1, "max_retries": 0},
        "human_effort": {"version": "dev"},
        "economics": {"version": "dev"},
        "serialization": {"version": "dev"},
    }


def test_fresh_lifecycle_is_locked_and_cannot_generate_or_execute(tmp_path):
    store = EvaluationStore(tmp_path / "protected")
    lifecycle = EvaluationLifecycle.new("development-protocol")
    store.create(lifecycle)

    assert lifecycle.stage == LifecycleStage.PREPARATION.value
    assert not list((tmp_path / "protected").glob("*.protected.json"))
    with pytest.raises(LifecycleError, match="researcher decision"):
        lifecycle.freeze(_configuration(), actor="tester", explicit_confirmation=f"FREEZE {lifecycle.run_id}")
    with pytest.raises(LifecycleError, match="researcher-approved frozen lifecycle"):
        generate_authorized_population(_development_recipes(), lifecycle=lifecycle, actor="tester")
    with pytest.raises(LifecycleError, match="execution requires"):
        lifecycle.start_execution(actor="tester", explicit_confirmation="", current_configuration_sha256="")


def test_development_lifecycle_gates_storage_reviewer_access_and_release(tmp_path):
    store = EvaluationStore(tmp_path / "protected")
    lifecycle = EvaluationLifecycle.new("development-protocol", development_fixture=True)
    store.create(lifecycle)
    for decision in RESEARCH_DECISIONS:
        lifecycle.approve_decision(
            decision, actor="fixture researcher", approved=True,
            rationale="test-only lifecycle integration fixture", evidence_locator="tests/test_evaluation_lifecycle.py",
        )
        store.save(lifecycle)
    config = _configuration()
    config_hash = lifecycle.freeze(config, actor="fixture researcher", explicit_confirmation=f"FREEZE {lifecycle.run_id}")
    store.save(lifecycle)
    population = generate_development_fixture_population(
        _development_recipes(), development_seed=b"lifecycle-development-seed",
        frozen_configuration_sha256=config_hash,
    )
    lifecycle.seal_population(population, store, actor="fixture researcher")
    store.save(lifecycle)
    lifecycle.register_commitment(
        published_sha256=population.commitment.reference_sha256,
        publication_locator="development fixture only; no publication", actor="fixture researcher",
    )
    store.save(lifecycle)
    lifecycle.start_execution(
        actor="fixture researcher",
        explicit_confirmation=f"START EVALUATION {lifecycle.run_id} {config_hash[:12]}",
        current_configuration_sha256=config_hash,
    )
    store.save(lifecycle)

    for expected_index in range(24):
        assignment = lifecycle._next_assignment()
        assert assignment is not None
        material = store.reviewer_material(lifecycle)
        assert material["case_id"] == assignment["case_id"]
        assert "expected_disposition" not in str(material)
        with pytest.raises(LifecycleError, match="protected until authorized release"):
            store.references_after_release(lifecycle)
        lifecycle.begin_assigned_case(
            case_id=assignment["case_id"], workflow_id=assignment["workflow_id"], block_id=assignment["block_id"],
            actor="fixture researcher", current_configuration_sha256=config_hash,
        )
        evidence = {"events": [{
            "case_id": assignment["case_id"], "workflow_id": assignment["workflow_id"],
            "event_type": "failure_handled", "timestamp_utc": "2026-12-27T00:00:00Z",
        }]}
        if assignment["workflow_id"] == "agent-assisted":
            lifecycle.record_active_execution_attempt({
                "attempt_id": f"fixture-attempt-{expected_index}", "attempt_sequence": 1,
                "status": "timeout", "model_digest": "model-digest",
            }, actor="fixture researcher")
            lifecycle.resume_active_case(actor="fixture researcher", current_configuration_sha256=config_hash)
        lifecycle.record_terminal_case(
            case_id=assignment["case_id"], workflow_id=assignment["workflow_id"], block_id=assignment["block_id"],
            terminal_status="technical_failure", decision=None, evidence=evidence,
            actor="fixture researcher", current_configuration_sha256=config_hash,
        )
        store.save(lifecycle)
    lifecycle.lock_execution(actor="fixture researcher", explicit_confirmation=f"LOCK RESULTS {lifecycle.run_id}")
    store.save(lifecycle)
    lifecycle.authorize_reference_release(
        actor="fixture researcher", explicit_confirmation=f"RELEASE REFERENCES {lifecycle.run_id}",
        evidence_locator="development fixture only",
    )
    store.save(lifecycle)
    assert lifecycle.verify_released_references(store, actor="fixture researcher")["status"] == "verified"
    store.save(lifecycle)
    scored = lifecycle.score_locked_cases(store, actor="fixture researcher")
    assert len(scored["case_scores"]) == 24
    assert all(not item["scored"] for item in scored["case_scores"].values())
    store.save(lifecycle)
    assert store.load(lifecycle.run_id).stage == LifecycleStage.SCORED.value


def test_atomic_write_succeeds_without_fchmod_and_keeps_posix_file_private(tmp_path, monkeypatch):
    import synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle as lifecycle_module

    monkeypatch.delattr(lifecycle_module.os, "fchmod", raising=False)
    real_fdopen = lifecycle_module.os.fdopen
    handles = []

    def tracked_fdopen(fd: int, mode: str):
        handle = real_fdopen(fd, mode)
        handles.append(handle)
        return handle

    monkeypatch.setattr(lifecycle_module.os, "fdopen", tracked_fdopen)
    target = tmp_path / "lifecycle.json"
    lifecycle_module.EvaluationStore._atomic_write(target, {"stage": "fixture"})

    assert json.loads(target.read_text(encoding="utf-8")) == {"stage": "fixture"}
    assert len(handles) == 1 and handles[0].closed
    assert list(tmp_path.iterdir()) == [target]
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_atomic_write_closes_untransferred_descriptor_after_permission_failure(tmp_path, monkeypatch):
    import synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle as lifecycle_module

    if os.name != "posix" or not hasattr(lifecycle_module.os, "fchmod"):
        pytest.skip("fchmod failure path exists only on POSIX")
    real_close = lifecycle_module.os.close
    closed: list[int] = []

    def tracked_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fchmod(_fd: int, _mode: int) -> None:
        raise OSError("simulated permission setup failure")

    monkeypatch.setattr(lifecycle_module.os, "close", tracked_close)
    monkeypatch.setattr(lifecycle_module.os, "fchmod", fail_fchmod)
    target = tmp_path / "lifecycle.json"

    with pytest.raises(OSError, match="simulated permission setup failure"):
        lifecycle_module.EvaluationStore._atomic_write(target, {"stage": "fixture"})

    assert len(closed) == 1
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_atomic_write_closes_descriptor_when_file_wrapper_creation_fails(tmp_path, monkeypatch):
    import synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle as lifecycle_module

    real_close = lifecycle_module.os.close
    closed: list[int] = []

    def tracked_close(fd: int) -> None:
        closed.append(fd)
        real_close(fd)

    def fail_fdopen(_fd: int, _mode: str):
        raise OSError("simulated file-wrapper creation failure")

    monkeypatch.setattr(lifecycle_module.os, "close", tracked_close)
    monkeypatch.setattr(lifecycle_module.os, "fdopen", fail_fdopen)
    target = tmp_path / "lifecycle.json"

    with pytest.raises(OSError, match="simulated file-wrapper creation failure"):
        lifecycle_module.EvaluationStore._atomic_write(target, {"stage": "fixture"})

    assert len(closed) == 1
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_atomic_write_closes_transferred_file_handle_when_sync_fails(tmp_path, monkeypatch):
    import synthetic_work_economics.experiments.invoice_processing.evaluation_lifecycle as lifecycle_module

    real_fdopen = lifecycle_module.os.fdopen
    handles = []

    def tracked_fdopen(fd: int, mode: str):
        handle = real_fdopen(fd, mode)
        handles.append(handle)
        return handle

    def fail_fsync(_fd: int) -> None:
        raise OSError("simulated synchronization failure")

    monkeypatch.setattr(lifecycle_module.os, "fdopen", tracked_fdopen)
    monkeypatch.setattr(lifecycle_module.os, "fsync", fail_fsync)
    target = tmp_path / "lifecycle.json"

    with pytest.raises(OSError, match="simulated synchronization failure"):
        lifecycle_module.EvaluationStore._atomic_write(target, {"stage": "fixture"})

    assert len(handles) == 1 and handles[0].closed
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
