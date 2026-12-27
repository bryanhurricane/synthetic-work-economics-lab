"""Handoff 2 freeze-candidate metadata, not an evaluation freeze."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .integrity import sha256_commitment
from .workflows import RetryPolicy


@dataclass(frozen=True)
class FreezeCandidate:
    schema_version: str
    business_rule_version: str
    retry_policy: RetryPolicy
    workflow_ids: tuple[str, str]
    scoring_version: str
    matching_status: str
    approval_status: str = "pending_researcher_review"
    implementation_commit: str | None = None
    dependency_lock_hash: str | None = None
    prompt_hash: str | None = None
    model_identity: str | None = None
    configuration_hash: str | None = None
    schema_versions: tuple[str, ...] = ()
    interface_version: str = "workbench-1"


def build_freeze_candidate(*, business_rule_version: str, scoring_version: str, retry_policy: RetryPolicy | None = None, implementation_commit: str | None = None, dependency_lock_hash: str | None = None, prompt_hash: str | None = None, model_identity: str | None = None, configuration_hash: str | None = None, schema_versions: tuple[str, ...] = ()) -> FreezeCandidate:
    return FreezeCandidate(
        "1.0", business_rule_version, retry_policy or RetryPolicy(), ("manual", "agent-assisted"),
        scoring_version, "proposed_pending_researcher_approval",
        approval_status="pending_researcher_review", implementation_commit=implementation_commit,
        dependency_lock_hash=dependency_lock_hash, prompt_hash=prompt_hash, model_identity=model_identity,
        configuration_hash=configuration_hash, schema_versions=schema_versions,
    )


def freeze_candidate_hash(candidate: FreezeCandidate) -> str:
    return sha256_commitment(asdict(candidate))
