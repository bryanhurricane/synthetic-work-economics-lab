"""Observed implementation metadata plus explicit researcher-supplied choices."""

from __future__ import annotations

import hashlib
import importlib.metadata
import platform
from dataclasses import asdict
from pathlib import Path
from typing import Any, Mapping

from .behavioral import MATERIALITY_CRITERIA_VERSION, MATERIALITY_APPROVAL_STATUS
from .freeze import build_freeze_candidate, freeze_candidate_hash
from .integrity import canonical_json_bytes, sha256_commitment
from .ollama_workflow import MODEL_OUTPUT_SCHEMA, SYSTEM_PROMPT, application_revision_metadata
from .rules import BUSINESS_RULE_VERSION, MATCHING_SPECIFICATION, EXPOSURE_METHODOLOGY_VERSION
from .scoring import SCORING_SEMANTICS_VERSION
from .contracts import field_registry_contract
from .dependency_lock import verify_dependency_lock

GENERATION_VERSION = "swe-evaluation-generator-1"
ALLOCATION_VERSION = "seeded-matched-pair-abba-v1"


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def collect_frozen_configuration(
    repository_root: str | Path,
    *,
    model_identity: Any,
    runtime_name: str,
    runtime_version: str | None,
    requested_inference_settings: Mapping[str, Any],
    runtime_confirmed_settings: Mapping[str, Any],
    retry_policy: Mapping[str, Any],
    matching_approval: Mapping[str, Any],
    behavioral_materiality_approval: Mapping[str, Any],
    financial_exposure_approval: Mapping[str, Any],
    human_effort_boundaries: Mapping[str, Any],
    economic_assumptions: Mapping[str, Any],
    approved_replacements: tuple[Mapping[str, Any], ...] = (),
) -> dict[str, Any]:
    """Capture code/runtime facts and require the researcher to supply choices.

    This function does not infer model suitability, a runtime's effective
    settings, matching approval, materiality, timing, or economics. Unknown
    runtime-confirmed settings must be recorded as unavailable by the caller.
    """
    root = Path(repository_root).resolve()
    revision = application_revision_metadata(str(root))
    if not revision.get("commit"):
        raise ValueError("repository commit is unavailable; cannot prepare a freeze candidate")
    source_files = {
        "app": root / "app.py",
        "workflows": root / "src/synthetic_work_economics/experiments/invoice_processing/workflows.py",
        "rules": root / "src/synthetic_work_economics/experiments/invoice_processing/rules.py",
        "grounding": root / "src/synthetic_work_economics/experiments/invoice_processing/grounding.py",
        "verification": root / "src/synthetic_work_economics/experiments/invoice_processing/verification.py",
        "behavioral": root / "src/synthetic_work_economics/experiments/invoice_processing/behavioral.py",
        "scoring": root / "src/synthetic_work_economics/experiments/invoice_processing/scoring.py",
        "matching": root / "src/synthetic_work_economics/experiments/invoice_processing/matching.py",
        "generation": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_generation.py",
        "allocation": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_generation.py",
        "lifecycle": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_lifecycle.py",
        "runtime": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_runtime.py",
        "configuration": root / "src/synthetic_work_economics/experiments/invoice_processing/evaluation_configuration.py",
        "dependency_lock": root / "requirements-lock.txt",
        "economics": root / "src/synthetic_work_economics/experiments/invoice_processing/economics.py",
    }
    missing = [name for name, path in source_files.items() if not path.is_file()]
    if missing:
        raise ValueError("required implementation files are unavailable: " + ", ".join(missing))
    source_hashes = {name: _file_sha256(path) for name, path in sorted(source_files.items())}
    schema_files = sorted((root / "schemas").glob("*.json"))
    schemas = {path.name: _file_sha256(path) for path in schema_files}
    dependency_status = verify_dependency_lock(root / "requirements-lock.txt")
    distributions = dependency_status["locked_packages"]
    pyproject = root / "pyproject.toml"
    dependency_snapshot = {
        "python": platform.python_version(),
        "distributions": distributions,
        "lockfile_sha256": dependency_status["lock_sha256"],
        "lockfile_verified_in_current_environment": dependency_status["verified"],
        "lockfile_mismatches": dependency_status["mismatches"],
        "resolved_platform": dependency_status["platform"],
        "resolved_machine": dependency_status["machine"],
        "pyproject_toml_sha256": _file_sha256(pyproject),
        "lockfile_status": "exact-pins; environment verified" if dependency_status["verified"] else "exact-pins; environment mismatch",
        "inventory_method": "requirements-lock.txt exact versions compared with active interpreter",
    }
    if not dependency_status["verified"]:
        raise ValueError("active environment does not match requirements-lock.txt: " + str(dependency_status["mismatches"]))
    dependency_digest = dependency_status["lock_sha256"]
    identity = {
        "identifier": str(getattr(model_identity, "model_name", "")),
        "digest": str(getattr(model_identity, "digest", "")),
        "quantization": str(getattr(model_identity, "quantization", "")),
        "parameter_size": str(getattr(model_identity, "parameter_size", "")),
        "provider": str(getattr(model_identity, "provider", "")),
        "approved_replacements": [dict(item) for item in approved_replacements],
        "approved_replacement_digests": [str(item.get("digest", "")) for item in approved_replacements],
    }
    if any(not identity[key] for key in ("identifier", "digest", "quantization", "parameter_size", "provider")):
        raise ValueError("selected model identity requires observed name, digest, quantization, parameter size, and provider")
    prompt_hash = hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest()
    schema_hash = hashlib.sha256(canonical_json_bytes(MODEL_OUTPUT_SCHEMA)).hexdigest()
    registry = field_registry_contract()
    registry_hash = sha256_commitment(registry)
    configuration = {
        "repository": {"commit": revision["commit"], "working_tree_clean": revision["working_tree_status"] == "clean", "working_tree_status": revision["working_tree_status"], "revision_source": revision["source"]},
        "application": {"version": importlib.metadata.version("synthetic-work-economics-lab"), "interface_version": "evaluation-workspace-1"},
        "dependencies": {"lock_sha256": dependency_digest, "versions": dependency_snapshot},
        "workflow": {"version": "invoice-workflow-1", "source_sha256": source_hashes["workflows"]},
        "business_rules": {"version": BUSINESS_RULE_VERSION, "source_sha256": source_hashes["rules"]},
        "field_registry": {"version": "1.0", "sha256": registry_hash, "contract": registry},
        "schemas": {"version": "1.0", "output_schema_sha256": schema_hash, "files": schemas},
        "prompt": {"sha256": prompt_hash, "source": "SYSTEM_PROMPT"},
        "scoring": {"version": SCORING_SEMANTICS_VERSION, "source_sha256": source_hashes["scoring"]},
        "behavioral_materiality": {"version": MATERIALITY_CRITERIA_VERSION, "status": MATERIALITY_APPROVAL_STATUS, "approval": dict(behavioral_materiality_approval), "source_sha256": source_hashes["behavioral"]},
        "financial_exposure": {"version": EXPOSURE_METHODOLOGY_VERSION, "approval": dict(financial_exposure_approval), "source_sha256": source_hashes["rules"]},
        "matching": {"status": matching_approval.get("status"), "approval": dict(matching_approval), "specification": dict(MATCHING_SPECIFICATION), "source_sha256": source_hashes["matching"]},
        "generation": {"version": GENERATION_VERSION, "source_sha256": source_hashes["generation"]},
        "allocation": {"version": ALLOCATION_VERSION, "source_sha256": source_hashes["allocation"]},
        "model": identity,
        "runtime": {"name": runtime_name, "version": runtime_version, "version_status": "confirmed" if runtime_version else "unavailable"},
        "requested_inference_settings": dict(requested_inference_settings),
        "runtime_confirmed_settings": dict(runtime_confirmed_settings),
        "retry_policy": dict(retry_policy),
        "human_effort": dict(human_effort_boundaries),
        "economics": dict(economic_assumptions),
        "serialization": {"canonical_json": "UTF-8; sorted keys; compact separators; ensure_ascii=true", "commitment_algorithm": "SHA-256", "source_sha256": _file_sha256(root / "src/synthetic_work_economics/experiments/invoice_processing/integrity.py")},
        "implementation_sources": source_hashes,
    }
    # Persist a candidate digest for traceability without implying approval.
    candidate = build_freeze_candidate(
        business_rule_version=BUSINESS_RULE_VERSION,
        scoring_version=SCORING_SEMANTICS_VERSION,
        implementation_commit=revision["commit"],
        dependency_lock_hash=dependency_digest,
        prompt_hash=prompt_hash,
        model_identity=f"{identity['identifier']}@{identity['digest']}",
        configuration_hash=sha256_commitment(configuration),
        schema_versions=("1.0",),
    )
    configuration["freeze_candidate"] = {"candidate": asdict(candidate), "sha256": freeze_candidate_hash(candidate), "approval_status": "pending_researcher_review"}
    return configuration
