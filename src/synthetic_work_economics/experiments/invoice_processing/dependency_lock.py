"""Dependency lock verification without introducing a resolver dependency."""

from __future__ import annotations

import hashlib
import importlib.metadata
import platform
import re
from pathlib import Path
from typing import Any


def _normalize_name(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def verify_dependency_lock(lock_path: str | Path) -> dict[str, Any]:
    """Check exact name/version pins against the active interpreter."""
    path = Path(lock_path)
    payload = path.read_bytes()
    expected: dict[str, str] = {}
    for raw in payload.decode("utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)", line)
        if not match:
            raise ValueError(f"dependency lock contains a non-exact or unsupported requirement: {line}")
        name, version = _normalize_name(match.group(1)), match.group(2)
        if name in expected:
            raise ValueError(f"dependency lock contains duplicate package {name}")
        expected[name] = version
    if not expected:
        raise ValueError("dependency lock has no exact package pins")
    installed = {_normalize_name(dist.metadata["Name"]): dist.version for dist in importlib.metadata.distributions() if dist.metadata.get("Name")}
    differences = {
        name: {"locked": version, "installed": installed.get(name)}
        for name, version in expected.items() if installed.get(name) != version
    }
    return {
        "verified": not differences,
        "lock_sha256": hashlib.sha256(payload).hexdigest(),
        "locked_packages": expected,
        "mismatches": differences,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
    }
