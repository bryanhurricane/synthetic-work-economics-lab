"""Persistent, non-evaluation workbench state and decision locking."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from .integrity import sha256_commitment


@contextmanager
def _exclusive_session_lock(lock_handle):
    """Hold an advisory lock using the host platform's standard library."""
    if os.name == "nt":
        import msvcrt
        import time

        lock_handle.seek(0, os.SEEK_END)
        if lock_handle.tell() == 0:
            lock_handle.write(b"\0")
            lock_handle.flush()
        lock_handle.seek(0)
        while True:
            try:
                msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) not in {33, 36} and exc.errno not in {11, 13, 36}:
                    raise
                time.sleep(0.05)
        try:
            yield
        finally:
            lock_handle.seek(0)
            msvcrt.locking(lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


@dataclass(frozen=True)
class DecisionRecord:
    case_id: str
    workflow_id: str
    decision: str
    submitted_at_utc: str
    output: Mapping[str, Any]
    locked: bool = True
    evidence_sha256: str | None = None


@dataclass(frozen=True)
class ExecutionAttemptRecord:
    """Append-only evidence for one practice model execution attempt."""

    attempt_id: str
    case_id: str
    attempt_sequence: int
    model_name: str | None
    model_digest: str | None
    runtime_configuration: Mapping[str, Any]
    status: str
    failure_reason: str | None
    created_at_utc: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    recovery_reason: str | None = None
    evidence_sha256: str | None = None


class SessionConflictError(RuntimeError):
    """Raised when a stale workbench session tries to overwrite newer state."""


@dataclass
class WorkbenchSession:
    session_id: str
    mode: str
    case_ids: list[str]
    presentation_order: list[str]
    completed: dict[str, DecisionRecord] = field(default_factory=dict)
    locked: bool = False
    settings: dict[str, Any] = field(default_factory=dict)
    created_at_utc: str | None = None
    last_activity_at_utc: str | None = None
    completed_at_utc: str | None = None
    timestamps_inferred: bool = False
    execution_attempts: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    workflow_id: str | None = None
    configuration_sha256: str | None = None
    review_intervals: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    active_operations: dict[str, dict[str, Any]] = field(default_factory=dict)
    storage_revision: int = 0

    def __post_init__(self) -> None:
        if len(self.case_ids) != len(set(self.case_ids)):
            raise ValueError("case IDs must be unique")
        if len(self.presentation_order) != len(set(self.presentation_order)):
            raise ValueError("presentation order must contain each case exactly once")
        if set(self.presentation_order) != set(self.case_ids):
            raise ValueError("presentation order must contain each authorized case exactly once")
        if type(self.storage_revision) is not int or self.storage_revision < 0:
            raise ValueError("storage revision must be a non-negative integer")

    @property
    def next_case_id(self) -> str | None:
        return next((case_id for case_id in self.presentation_order if case_id not in self.completed), None)

    def record_decision(self, record: DecisionRecord) -> None:
        if self.locked: raise ValueError("session is locked")
        self.validate_workflow(record.workflow_id)
        if record.case_id not in self.case_ids: raise ValueError("unknown case ID")
        if record.case_id in self.completed: raise ValueError("case decision already locked; resume cannot repeat it")
        if any(item.get("case_id") == record.case_id for item in self.active_operations.values()):
            raise ValueError("case has an active inference, review, or recovery operation")
        if self.configuration_sha256 is None:
            self.configuration_sha256 = sha256_commitment(self.settings)
        record = replace(record, evidence_sha256=decision_record_commitment(record))
        self.completed[record.case_id] = record
        for interval in self.review_intervals.get(record.case_id, []):
            interval.pop("evidence_sha256", None)
            interval["status"] = "completed"
            interval["checkpoint_at_utc"] = record.submitted_at_utc
            interval["evidence_sha256"] = sha256_commitment(interval)
        self.last_activity_at_utc = record.submitted_at_utc
        if self.next_case_id is None:
            self.completed_at_utc = record.submitted_at_utc

    def record_attempt(self, record: ExecutionAttemptRecord) -> None:
        if self.locked:
            raise ValueError("session is locked")
        self.validate_workflow("agent-assisted")
        if record.case_id not in self.case_ids:
            raise ValueError("unknown case ID")
        if record.case_id in self.completed:
            raise ValueError("case decision already locked; cannot add an execution attempt")
        attempts = self.execution_attempts.setdefault(record.case_id, [])
        if any(item.get("attempt_id") == record.attempt_id for item in attempts):
            return
        allowance = self.settings.get("practice_recovery_attempts", 1)
        if type(allowance) is not int or allowance < 0:
            raise ValueError("practice recovery allowance must be a non-negative integer")
        if attempts and record.recovery_reason not in {"technical_failure", "material_deficiency"}:
            raise ValueError("replacement execution requires explicit technical-failure or material-deficiency authorization")
        if len(attempts) >= 1 + allowance:
            raise ValueError("practice recovery allowance has been used")
        expected_sequence = len(attempts) + 1
        if record.attempt_sequence != expected_sequence:
            raise ValueError("execution attempt sequence must be contiguous")
        if self.configuration_sha256 is None:
            self.configuration_sha256 = sha256_commitment(self.settings)
        attempts.append(asdict(replace(record, evidence_sha256=attempt_record_commitment(record))))
        self.last_activity_at_utc = record.created_at_utc

    def validate_workflow(self, workflow_id: str) -> None:
        if self.workflow_id is None:
            raise ValueError("historical session has no unambiguous workflow identity")
        if self.workflow_id != workflow_id:
            raise ValueError(f"session belongs to workflow {self.workflow_id!r}, not {workflow_id!r}")

    def checkpoint_review_interval(self, interval_id: str, case_id: str, status: str, active_duration_ms: str, timestamp_utc: str, elapsed_duration_ms: str | None = None) -> None:
        """Persist idempotent timer evidence; duration is checkpointed, never inferred across reloads."""
        if status not in {"active", "paused", "interrupted", "completed"}:
            raise ValueError("invalid review interval status")
        if case_id not in self.case_ids:
            raise ValueError("unknown case ID for review interval")
        if self.configuration_sha256 is None:
            self.configuration_sha256 = sha256_commitment(self.settings)
        intervals = self.review_intervals.setdefault(case_id, [])
        prior = next((item for item in intervals if item.get("interval_id") == interval_id), None)
        interruptions = list(prior.get("interruption_history", [])) if prior else []
        if status == "interrupted" and (not prior or prior.get("status") != "interrupted"):
            interruptions.append({"timestamp_utc": timestamp_utc, "active_duration_ms": str(active_duration_ms), "elapsed_duration_ms": elapsed_duration_ms})
        effort_completeness = "partial" if interruptions or (prior and prior.get("effort_completeness") == "partial") else "complete"
        elapsed_completeness = "unavailable" if interruptions or (prior and prior.get("elapsed_completeness") == "unavailable") else "complete" if elapsed_duration_ms is not None else "unavailable"
        candidate = {"interval_id": interval_id, "case_id": case_id, "workflow_id": self.workflow_id, "status": status,
                     "active_duration_ms": str(active_duration_ms), "elapsed_duration_ms": elapsed_duration_ms,
                     "interruption_history": interruptions, "effort_completeness": effort_completeness,
                     "elapsed_completeness": elapsed_completeness, "checkpoint_at_utc": timestamp_utc}
        candidate["evidence_sha256"] = sha256_commitment(candidate)
        for index, existing in enumerate(intervals):
            if existing.get("interval_id") == interval_id:
                intervals[index] = candidate
                self.last_activity_at_utc = timestamp_utc
                return
        intervals.append(candidate)
        self.last_activity_at_utc = timestamp_utc

    def lock(self) -> None:
        if self.next_case_id is not None: raise ValueError("cannot lock session before all cases are completed")
        self.locked = True

    def begin_operation(self, operation_id: str, case_id: str, kind: str, timestamp_utc: str) -> None:
        if self.locked or case_id not in self.case_ids or case_id in self.completed:
            raise ValueError("cannot begin an operation for this session or case")
        if kind not in {"inference", "review", "recovery"}:
            raise ValueError("unsupported active operation kind")
        if not isinstance(operation_id, str) or not operation_id or operation_id in self.active_operations:
            raise ValueError("active operation identity is invalid or duplicated")
        if any(item.get("case_id") == case_id for item in self.active_operations.values()):
            raise ValueError("an operation is already active for this case")
        self.active_operations[operation_id] = {"case_id": case_id, "kind": kind, "started_at_utc": timestamp_utc}
        self.last_activity_at_utc = timestamp_utc

    def end_operation(self, operation_id: str, timestamp_utc: str) -> None:
        if operation_id not in self.active_operations:
            return
        del self.active_operations[operation_id]
        self.last_activity_at_utc = timestamp_utc


class WorkbenchStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, session: WorkbenchSession) -> Path:
        _validate_session_id(session.session_id)
        path = self.root / f"{session.session_id}.json"
        lock_path = self.root / f".{session.session_id}.lock"
        deletion_marker = self.root / f".deleted-{session.session_id}.json"
        with lock_path.open("a+b") as lock_handle:
            with _exclusive_session_lock(lock_handle):
                if deletion_marker.exists() or deletion_marker.is_symlink():
                    raise SessionConflictError("this session has a persistent deletion marker and cannot be recreated")
                current_revision = 0
                if path.exists():
                    try:
                        current_revision = int(json.loads(path.read_text(encoding="utf-8")).get("storage_revision", 0))
                    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                        raise SessionConflictError("durable session record cannot be safely revised; reload or recover the saved file") from exc
                if current_revision != session.storage_revision:
                    raise SessionConflictError(f"stale session revision {session.storage_revision}; durable revision is {current_revision}. Reload the latest session before continuing.")
                if not path.exists() and session.storage_revision > 0:
                    raise SessionConflictError("this session was deleted or is no longer present; stale writes cannot recreate it")
                next_revision = current_revision + 1
                serialized = asdict(session)
                serialized["storage_revision"] = next_revision
                data = json.dumps(serialized, indent=2, sort_keys=True) + "\n"
                fd, temporary = tempfile.mkstemp(prefix=f".{session.session_id}.", suffix=".tmp", dir=self.root)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temporary, path)
                    session.storage_revision = next_revision
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
        return path

    def deletion_eligibility(self, session_id: str) -> "SessionDeletionEligibility":
        _validate_session_id(session_id)
        path = self.root / f"{session_id}.json"
        lock_path = self.root / f".{session_id}.lock"
        marker_path = self.root / f".deleted-{session_id}.json"
        try:
            if (path.is_symlink() or path.resolve().parent != self.root.resolve()
                    or lock_path.is_symlink() or lock_path.resolve().parent != self.root.resolve()
                    or marker_path.is_symlink()):
                return SessionDeletionEligibility(False, "Session identity or file path is ambiguous.")
            with lock_path.open("a+b") as lock_handle:
                with _exclusive_session_lock(lock_handle):
                    if not path.exists():
                        return SessionDeletionEligibility(False, "Session record no longer exists.")
                    raw_record = path.read_bytes()
                    session = self.load(session_id)
                    if marker_path.exists() and not _deletion_marker_matches(marker_path, session_id, raw_record):
                        return SessionDeletionEligibility(False, "Persistent deletion marker is unverifiable; the record is protected.")
                    return _session_deletion_eligibility(session, session_id)
        except FileNotFoundError:
            return SessionDeletionEligibility(False, "Session record no longer exists.")
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, RuntimeError) as exc:
            detail = str(exc).strip() or "persisted record validation failed"
            return SessionDeletionEligibility(False, f"Session identity or persisted evidence cannot be verified: {detail}")

    def delete_incomplete_practice_session(self, session_id: str) -> "SessionDeletionResult":
        """Delete one eligible local practice session under the same save lock."""
        _validate_session_id(session_id)
        path = self.root / f"{session_id}.json"
        lock_path = self.root / f".{session_id}.lock"
        marker_path = self.root / f".deleted-{session_id}.json"
        try:
            if (path.is_symlink() or path.resolve().parent != self.root.resolve()
                    or lock_path.is_symlink() or lock_path.resolve().parent != self.root.resolve()
                    or marker_path.is_symlink()):
                return SessionDeletionResult(False, session_id, "Session identity or file path is ambiguous.")
            with lock_path.open("a+b") as lock_handle:
                with _exclusive_session_lock(lock_handle):
                    if not path.exists():
                        return SessionDeletionResult(False, session_id, "Session record no longer exists.")
                    try:
                        raw_record = path.read_bytes()
                        session = self.load(session_id)
                    except FileNotFoundError:
                        return SessionDeletionResult(False, session_id, "Session record no longer exists.")
                    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                        detail = str(exc).strip() or "persisted record validation failed"
                        return SessionDeletionResult(False, session_id, f"Session identity or persisted evidence cannot be verified: {detail}")
                    if marker_path.exists() and not _deletion_marker_matches(marker_path, session_id, raw_record):
                        return SessionDeletionResult(False, session_id, "Persistent deletion marker is unverifiable; the record was retained.")
                    eligibility = _session_deletion_eligibility(session, session_id)
                    if not eligibility.eligible:
                        return SessionDeletionResult(False, session_id, eligibility.reason)
                    marker_created = False
                    if not marker_path.exists():
                        try:
                            _create_deletion_marker(marker_path, session_id, raw_record)
                            marker_created = True
                        except FileExistsError:
                            if not _deletion_marker_matches(marker_path, session_id, raw_record):
                                return SessionDeletionResult(False, session_id, "Persistent deletion marker is unverifiable; the record was retained.")
                    try:
                        path.unlink()
                    except OSError:
                        if marker_created:
                            try:
                                marker_path.unlink()
                            except OSError:
                                pass
                        raise
                    return SessionDeletionResult(True, session_id, "Incomplete practice session deleted.", eligibility.completed_case_count, eligibility.attempt_count)
        except OSError as exc:
            return SessionDeletionResult(False, session_id, f"Deletion failed; the session was retained. Check file and lock permissions. ({exc})")

    def load(self, session_id: str) -> WorkbenchSession:
        _validate_session_id(session_id)
        data = json.loads((self.root / f"{session_id}.json").read_text(encoding="utf-8"))
        if not isinstance(data, Mapping):
            raise ValueError("persisted session must be a JSON object")
        if not isinstance(data.get("case_ids"), list) or not isinstance(data.get("presentation_order"), list):
            raise ValueError("persisted session case identifiers are malformed")
        raw_completed = data.get("completed", {})
        if not isinstance(raw_completed, Mapping):
            raise ValueError("persisted completed-case collection is malformed")
        completed = {}
        for key, value in raw_completed.items():
            if not isinstance(value, Mapping):
                raise ValueError("persisted completed-case record is malformed")
            try:
                completed[key] = DecisionRecord(**value)
            except (TypeError, ValueError) as exc:
                raise ValueError("persisted completed-case record is malformed") from exc
        data["completed"] = completed
        if not data.get("created_at_utc"):
            timestamps = [record.submitted_at_utc for record in data["completed"].values()]
            data["created_at_utc"] = min(timestamps) if timestamps else None
            data["last_activity_at_utc"] = max(timestamps) if timestamps else None
            data["completed_at_utc"] = max(timestamps) if timestamps and len(data["completed"]) == len(data.get("case_ids", [])) else None
            data["timestamps_inferred"] = bool(timestamps)
        data.setdefault("storage_revision", 0)
        try:
            session = WorkbenchSession(**data)
        except (TypeError, ValueError) as exc:
            raise ValueError("persisted session structure is malformed") from exc
        structure_issue = _session_deletion_structure_issue(session, session_id)
        if structure_issue:
            raise ValueError(structure_issue)
        return session


@dataclass(frozen=True)
class SessionDeletionEligibility:
    eligible: bool
    reason: str
    completed_case_count: int = 0
    total_case_count: int = 0
    attempt_count: int = 0


@dataclass(frozen=True)
class SessionDeletionResult:
    deleted: bool
    session_id: str
    reason: str
    completed_case_count: int = 0
    attempt_count: int = 0


def _validate_session_id(session_id: str) -> None:
    if not isinstance(session_id, str) or not re.fullmatch(r"session-[A-Za-z0-9][A-Za-z0-9_-]{0,63}", session_id):
        raise ValueError("invalid or unsafe session identifier")


def _create_deletion_marker(path: Path, session_id: str, record: bytes) -> None:
    marker = {"schema_version": 1, "session_id": session_id, "record_sha256": hashlib.sha256(record).hexdigest()}
    created = False
    try:
        with path.open("x", encoding="utf-8") as handle:
            created = True
            handle.write(json.dumps(marker, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except OSError:
        if created:
            try:
                path.unlink()
            except OSError:
                pass
        raise
    try:
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError:
        # The marker file itself is durable where directory fsync is unsupported.
        pass


def _deletion_marker_matches(path: Path, session_id: str, record: bytes) -> bool:
    try:
        marker = json.loads(path.read_text(encoding="utf-8"))
        return (
            isinstance(marker, Mapping)
            and marker.get("schema_version") == 1
            and marker.get("session_id") == session_id
            and marker.get("record_sha256") == hashlib.sha256(record).hexdigest()
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _session_deletion_structure_issue(session: WorkbenchSession, requested_id: str) -> str | None:
    if (not isinstance(session, WorkbenchSession) or not isinstance(session.session_id, str)
            or session.session_id != requested_id
            or (session.workflow_id is not None and not isinstance(session.workflow_id, str))):
        return "Session identity is ambiguous or malformed."
    if not isinstance(session.case_ids, list) or not all(isinstance(item, str) for item in session.case_ids):
        return "Persisted case identifiers are malformed."
    case_ids = set(session.case_ids)
    if not isinstance(session.settings, Mapping) or not isinstance(session.completed, Mapping):
        return "Persisted session settings or completed-case records are malformed."
    for case_id, record in session.completed.items():
        if (case_id not in case_ids or not isinstance(record, DecisionRecord)
                or record.case_id != case_id or not isinstance(record.workflow_id, str)
                or not isinstance(record.decision, str) or not isinstance(record.submitted_at_utc, str)
                or type(record.locked) is not bool or not isinstance(record.output, Mapping)):
            return "Persisted completed-case record is malformed."
    if not isinstance(session.execution_attempts, Mapping):
        return "Persisted execution-attempt collection is malformed."
    for case_id, attempts in session.execution_attempts.items():
        if case_id not in case_ids or not isinstance(attempts, list):
            return "Persisted execution-attempt collection is malformed."
        for attempt in attempts:
            if not isinstance(attempt, Mapping):
                return "Persisted execution-attempt record is malformed."
            if (not isinstance(attempt.get("attempt_id"), str) or not attempt.get("attempt_id")
                    or attempt.get("case_id") != case_id
                    or type(attempt.get("attempt_sequence")) is not int or attempt["attempt_sequence"] < 1
                    or not isinstance(attempt.get("status"), str)
                    or ("runtime_configuration" in attempt and not isinstance(attempt["runtime_configuration"], Mapping))
                    or ("payload" in attempt and not isinstance(attempt["payload"], Mapping))):
                return "Persisted execution-attempt record is malformed."
    if not isinstance(session.review_intervals, Mapping):
        return "Persisted review-interval collection is malformed."
    for case_id, intervals in session.review_intervals.items():
        if case_id not in case_ids or not isinstance(intervals, list):
            return "Persisted review-interval collection is malformed."
        for interval in intervals:
            if (not isinstance(interval, Mapping) or not isinstance(interval.get("status"), str)
                    or interval.get("status") not in {"active", "paused", "interrupted", "completed"}
                    or interval.get("case_id", case_id) != case_id):
                return "Persisted review-interval record is malformed."
    if not isinstance(session.active_operations, Mapping):
        return "Persisted active-operation collection is malformed."
    for operation_id, operation in session.active_operations.items():
        if (not isinstance(operation_id, str) or not operation_id or not isinstance(operation, Mapping)
                or not isinstance(operation.get("case_id"), str) or operation.get("case_id") not in case_ids
                or not isinstance(operation.get("kind"), str)
                or operation.get("kind") not in {"inference", "review", "recovery"}
                or not isinstance(operation.get("started_at_utc"), str)):
            return "Persisted active-operation record is malformed."
    return None


def _session_deletion_eligibility(session: WorkbenchSession, requested_id: str) -> SessionDeletionEligibility:
    completed = len(session.completed) if isinstance(getattr(session, "completed", None), Mapping) else 0
    total = len(session.case_ids) if isinstance(getattr(session, "case_ids", None), list) else 0
    structure_issue = _session_deletion_structure_issue(session, requested_id)
    if structure_issue:
        return SessionDeletionEligibility(False, structure_issue, completed, total, 0)
    attempts = sum(len(items) for items in session.execution_attempts.values())
    if session.session_id != requested_id or session.workflow_id not in {"manual", "agent-assisted"} or not total:
        return SessionDeletionEligibility(False, "Session identity is ambiguous or incomplete.", completed, total, attempts)
    if session.mode != "practice" or session.settings.get("protected_research_artifact") is True or session.settings.get("evaluation_artifact") is True:
        return SessionDeletionEligibility(False, "Evaluation and protected research records cannot be deleted.", completed, total, attempts)
    if completed > total or any(case_id not in session.case_ids for case_id in session.completed):
        return SessionDeletionEligibility(False, "Persisted session identity or disposition records are inconsistent.", completed, total, attempts)
    if session.locked or completed == total:
        return SessionDeletionEligibility(False, "Completed session protected.", completed, total, attempts)
    if session.active_operations:
        return SessionDeletionEligibility(False, "Inference, review, or recovery operation in progress.", completed, total, attempts)
    if any(item.get("status") == "active" for intervals in session.review_intervals.values() for item in intervals):
        return SessionDeletionEligibility(False, "Review in progress.", completed, total, attempts)
    integrity = verify_session_evidence(session)
    if integrity["status"] == "invalid":
        return SessionDeletionEligibility(False, "Persisted evidence integrity cannot be verified.", completed, total, attempts)
    if integrity["status"] == "legacy_uncommitted" and (completed or attempts or session.review_intervals):
        return SessionDeletionEligibility(False, "Persisted evidence is uncommitted or unverifiable.", completed, total, attempts)
    return SessionDeletionEligibility(True, "Incomplete practice session; explicit confirmation required.", completed, total, attempts)


def _record_payload(record: DecisionRecord | ExecutionAttemptRecord) -> dict[str, Any]:
    payload = asdict(record)
    payload.pop("evidence_sha256", None)
    return payload


def decision_record_commitment(record: DecisionRecord) -> str:
    return sha256_commitment(_record_payload(record))


def attempt_record_commitment(record: ExecutionAttemptRecord) -> str:
    return sha256_commitment(_record_payload(record))


def verify_session_evidence(session: WorkbenchSession) -> dict[str, Any]:
    """Check internal evidence/configuration consistency without claiming custody."""
    problems: list[str] = []
    legacy_uncommitted: list[str] = []
    if session.configuration_sha256 is None:
        legacy_uncommitted.append("session configuration has no stored fingerprint")
    elif sha256_commitment(session.settings) != session.configuration_sha256:
        problems.append("session settings do not match their stored fingerprint")
    for case_id, record in session.completed.items():
        if case_id != record.case_id:
            problems.append(f"decision key/case mismatch for {case_id}")
        if not record.locked:
            problems.append(f"decision for {case_id} is not locked")
        record_payload = record.output if isinstance(record.output, Mapping) else {}
        if not isinstance(record.output, Mapping):
            problems.append(f"decision payload is malformed for {case_id}")
        output = record_payload.get("reviewed_output", record_payload.get("output", {}))
        source_invoice = record_payload.get("source_invoice")
        if not isinstance(source_invoice, Mapping):
            legacy_uncommitted.append(f"decision {case_id} has no original source snapshot")
        elif source_invoice.get("case_id") != case_id:
            problems.append(f"source snapshot case mismatch for {case_id}")
        output_decision = output.get("decision") if isinstance(output, Mapping) else None
        if output_decision is not None and output_decision != record.decision:
            problems.append(f"decision/output mismatch for {case_id}")
        if record.evidence_sha256 is None:
            legacy_uncommitted.append(f"decision {case_id} has no evidence fingerprint")
        elif decision_record_commitment(record) != record.evidence_sha256:
            problems.append(f"decision evidence fingerprint mismatch for {case_id}")
    for case_id, attempts in session.execution_attempts.items():
        if not isinstance(attempts, list):
            problems.append(f"attempt collection is malformed for {case_id}")
            continue
        seen: set[str] = set()
        for expected, attempt in enumerate(attempts, start=1):
            if not isinstance(attempt, Mapping):
                problems.append(f"malformed attempt record for {case_id} at sequence {expected}")
                continue
            if attempt.get("case_id") != case_id:
                problems.append(f"attempt case mismatch for {case_id}")
            if attempt.get("attempt_sequence") != expected:
                problems.append(f"attempt sequence gap for {case_id}")
            attempt_id = attempt.get("attempt_id")
            if not isinstance(attempt_id, str) or not attempt_id or attempt_id in seen:
                problems.append(f"missing or duplicate attempt ID for {case_id}")
            else:
                seen.add(attempt_id)
            digest = attempt.get("evidence_sha256")
            attempt_payload = attempt.get("payload") if isinstance(attempt.get("payload"), Mapping) else {}
            source_invoice = attempt_payload.get("source_invoice")
            if not isinstance(source_invoice, Mapping):
                legacy_uncommitted.append(f"attempt {case_id}/{attempt_id} has no original source snapshot")
            elif source_invoice.get("case_id") != case_id:
                problems.append(f"attempt source snapshot mismatch for {case_id}/{attempt_id}")
            if digest is None:
                legacy_uncommitted.append(f"attempt {case_id}/{attempt_id} has no evidence fingerprint")
            else:
                candidate = dict(attempt)
                candidate.pop("evidence_sha256", None)
                if sha256_commitment(candidate) != digest:
                    problems.append(f"attempt evidence fingerprint mismatch for {case_id}/{attempt_id}")
            runtime = attempt.get("runtime_configuration") or {}
            configuration_digest = runtime.get("configuration_sha256") if isinstance(runtime, Mapping) else None
            if configuration_digest:
                runtime_candidate = dict(runtime)
                runtime_candidate.pop("configuration_sha256", None)
                expected_configuration_digest = sha256_commitment({
                    "model_name": attempt.get("model_name"),
                    "model_digest": runtime_candidate.get("requested_model_digest"),
                    "runtime_configuration": runtime_candidate,
                })
                if expected_configuration_digest != configuration_digest:
                    problems.append(f"model configuration fingerprint mismatch for {case_id}/{attempt_id}")
    for case_id, intervals in session.review_intervals.items():
        seen_intervals: set[str] = set()
        for interval in intervals:
            interval_id = interval.get("interval_id") if isinstance(interval, Mapping) else None
            if not interval_id or interval_id in seen_intervals or interval.get("case_id") != case_id:
                problems.append(f"invalid or duplicate review interval for {case_id}")
                continue
            seen_intervals.add(interval_id)
            candidate = dict(interval)
            digest = candidate.pop("evidence_sha256", None)
            if digest != sha256_commitment(candidate):
                problems.append(f"review interval fingerprint mismatch for {case_id}/{interval_id}")
    return {"status": "invalid" if problems else "legacy_uncommitted" if legacy_uncommitted else "verified", "problems": tuple(problems), "legacy_uncommitted": tuple(legacy_uncommitted), "custody_proven": False}


def new_session(mode: str, case_ids: list[str], presentation_order: list[str] | None = None, workflow_id: str | None = None) -> WorkbenchSession:
    if mode not in {"demonstration", "practice", "evaluation", "results"}: raise ValueError("invalid workbench mode")
    if len(case_ids) != len(set(case_ids)): raise ValueError("case IDs must be unique")
    order = list(case_ids) if presentation_order is None else presentation_order
    if len(order) != len(set(order)):
        raise ValueError("presentation order must contain each case exactly once")
    if set(order) != set(case_ids): raise ValueError("presentation order must cover case IDs")
    created = now_utc()
    return WorkbenchSession(f"session-{uuid.uuid4().hex[:12]}", mode, list(case_ids), list(order), created_at_utc=created, last_activity_at_utc=created, workflow_id=workflow_id)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
