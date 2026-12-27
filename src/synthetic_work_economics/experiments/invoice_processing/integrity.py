"""Canonicalization and assignment primitives for later evaluation use."""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from typing import Any, Iterable


def canonical_json_bytes(value: Any) -> bytes:
    """Canonical UTF-8 JSON bytes for commitment and verification."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return text.encode("utf-8")


def sha256_commitment(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def randomized_order(case_ids: Iterable[str], seed: int) -> list[str]:
    """Return a deterministic presentation order for supplied IDs only."""
    ordered = list(case_ids)
    if len(ordered) != len(set(ordered)):
        raise ValueError("case IDs must be unique")
    rng = random.Random(seed)
    rng.shuffle(ordered)
    return ordered


def verify_commitment(value: Any, expected_sha256: str) -> bool:
    return sha256_commitment(value) == expected_sha256


@dataclass(frozen=True)
class SealedArtifact:
    """A commitment over caller-supplied metadata or practice artifacts."""

    sha256: str
    canonical_size: int


def seal_artifact(value: Any) -> SealedArtifact:
    """Create a non-evaluation commitment without storing or generating the artifact."""
    payload = canonical_json_bytes(value)
    return SealedArtifact(hashlib.sha256(payload).hexdigest(), len(payload))


def verify_sealed_artifact(value: Any, seal: SealedArtifact) -> bool:
    payload = canonical_json_bytes(value)
    return len(payload) == seal.canonical_size and hashlib.sha256(payload).hexdigest() == seal.sha256
