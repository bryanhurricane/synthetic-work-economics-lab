# Handoff 3A: Controlled Evaluation Infrastructure

## Status and boundary

This change adds development-tested generation and lifecycle primitives. It does not freeze a configuration, create a formal population, create a formal seed or answer key, publish a commitment, or run evaluation. Evaluation remains locked in `app.py`.

The generator accepts independently authored `EvaluationRecipe` objects. It validates the 24-case composition, pair and category metadata, uniqueness, practice separation, reference-contract validity, and matching before materializing opaque case IDs and the four ABBA blocks. Its deterministic entry point is named `generate_development_fixture_population` and accepts only an explicit development seed. Formal generation uses an internal 256-bit seed and is gated on a lifecycle record in the frozen stage. No formal recipes exist in this repository.

The lifecycle/store APIs are not yet connected to the Streamlit Evaluation workspace or to the established manual/agent practice workflows. They must not be used to conduct the experiment. The lifecycle integration test uses authored development fixtures in a temporary directory only.

## Architecture

- `contracts.validate_evaluation_manifest` validates the protocol's 24-case, 12-pair population, category totals, four ABBA blocks, within-block positions, expected-outcome balance, and matching relationships.
- `matching.py` remains the single matching implementation. Generation rejects incomplete matching; it does not relax rules or retry selectively.
- `evaluation_generation.py` provides recipe validation, opaque IDs, seeded allocation, a protected all-case artifact, one-case reviewer material, and canonical source/assignment/reference/configuration digests.
- `evaluation_lifecycle.py` provides the ten gated lifecycle stages, recorded decision approvals, freeze fingerprint, sequential assignment checks, case locking, release/verification gates, and append-oriented local files with restrictive permissions.
- Existing contracts, practice fixtures, matcher, canonical JSON/SHA-256 helpers, scorer, and session lock are reused. No general provider, practice session, or economic implementation was replaced.

The store distinguishes procedural blinding, local file permissions, and cryptographic integrity. These do not establish independent evaluator custody. A person with access to the local protected directory can inspect its contents. Formal custody arrangements remain a researcher decision and operational requirement.

## Required configuration approvals

`RESEARCH_DECISIONS` records explicit approve/no-go entries with researcher identity, rationale, evidence locator, and time for these topics: population/design; reference completeness/scoring; matching/complexity; behavioral materiality; model/digest; requested/runtime settings; retries/recovery/stopping; technical failures; timing; economics; exposure; custody; and interruption/deviation rules.

Freeze also requires the exact clean repository commit, dependency lock hash and versions, workflow/rule/schema/prompt/scoring fingerprints, matching approval status, model identity/digest/quantization/size, runtime version, requested settings separate from confirmed settings, and a consistent bounded retry policy. The implementation validates required shape and presence; it cannot determine that the scientific choices are appropriate. A researcher must supply evidence-backed values.

## Generation, matching, and allocation

For each category, recipes must supply two independently authored cases per matched pair. The accepted totals are 8 routine, 4 benign discrepancy, 4 material discrepancy, and 8 exception cases. Matching requires the current `matching.py` exact tiers and tolerances plus matching expected disposition and discrepancy subtype. Generation assigns one member of each authored pair to each workflow, checks a complete deterministic match, then splits each arm's category counts evenly across its two ABBA blocks and shuffles positions from the internal seed.

This preserves current proposed matching criteria; it does not approve them. Matching tolerances, zero/missing totals, exposure bands, exception-complexity criteria, and remaining materiality decisions still require researcher approval before freeze.

## Commitment and release procedure

The reference-answer commitment is SHA-256 over canonical UTF-8 JSON. Separate digests cover normalized sources, assignments, manifest, and frozen configuration. A future approved operator must register the exact reference digest and a durable publication locator before execution. After all 24 assigned cases are terminal and locked, reference release is explicitly authorized. Verification checks the released answer digest and source/assignment/manifest digests before the existing material-field scorer can run. Altered evidence blocks scoring; the store refuses replacement of existing sealed or scored files.

The current library records a publication locator, but does not publish the commitment. No publication has occurred. The protocol requires an externally visible, timestamped pre-execution commitment before any formal execution.

## Researcher-facing API sequence (not evaluation authorization)

There is no researcher CLI or Evaluation UI for these transitions yet. The APIs below describe the implemented primitive sequence for an isolated development fixture; do not substitute actual recipes or configuration until the researcher separately approves the protocol and the missing application integration is accepted.

```python
from synthetic_work_economics.experiments.invoice_processing import (
    EvaluationLifecycle, EvaluationStore, RESEARCH_DECISIONS,
)

store = EvaluationStore()  # ~/.synthetic-work-economics-lab/evaluation
run = EvaluationLifecycle.new(protocol_version="<approved protocol version>")
store.create(run)

# For every RESEARCH_DECISIONS entry, record a specific approved or no-go
# decision with researcher identity, rationale, and evidence locator:
run.approve_decision(
    decision="<one RESEARCH_DECISIONS value>", actor="<researcher>",
    approved=False, rationale="<decision and evidence>",
    evidence_locator="<durable record locator>",
)
store.save(run)

# A no-go leaves freeze blocked. Only after all choices are approved and the
# complete configuration is reviewed may a researcher call:
# digest = run.freeze(configuration, actor="<researcher>",
#     explicit_confirmation=f"FREEZE {run.run_id}")
# store.save(run)
```

After approved freeze, the remaining methods are `seal_population`, `register_commitment`, `start_execution`, `begin_assigned_case`, `checkpoint_active_case`, `resume_active_case`, `record_terminal_case`, `lock_execution`, `authorize_reference_release`, `verify_released_references`, and `score_locked_cases`. The storage object must be saved after each successful lifecycle mutation. These methods currently have no atomic coordinator or app-level operator flow; interrupted writes between a state mutation and `store.save` require manual reconciliation and are not acceptable for formal execution.

## Known limitations and required corrective work

1. The Evaluation workspace does not read or advance lifecycle records and has no controlled case runner. Existing workbench workflows are not yet connected to ABBA assignments, frozen config, or protected case delivery.
2. The lifecycle currently allows technical-failure closure for any assigned case, including manual cases; a researcher-approved terminal-state policy must be enforced before execution.
3. Frozen configuration is a validated mapping, not a complete collector of actual repository, dependency, prompt, runtime, Ollama, and token telemetry. Runtime confirmation and adapter enforcement remain to be integrated.
4. Full post-execution case/workflow/block/category analysis and economic reconstruction/export are not implemented by this lifecycle module. It currently invokes the existing scorer only.
5. Recipe contract validity does not independently prove reference-answer completeness or source truth. The independent authoring and review procedure needs explicit fixtures and acceptance evidence.
6. Local file permissions and hashes are not tamper-proof custody. There is no independent evaluator service or immutable external evidence channel.
7. The reported stale “Unfinished” browser label was not reproduced in this code review. The label is recomputed from persisted completion state on every render. Browser verification remains outstanding.

## Validation evidence

The targeted generation, manifest, and lifecycle tests use synthetic development fixtures and temporary storage. They do not provide scientific validation or formal evaluation evidence. See `docs/formal-evaluation-readiness-checklist.md` for current acceptance status and blockers.
