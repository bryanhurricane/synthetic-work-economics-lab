# Handoff 3A-R: Controlled evaluation integration and operational readiness

## Status and boundary

This handoff integrates the Handoff 3A lifecycle primitives and demonstrates them only with isolated, explicitly marked development fixtures and mocked providers. It does not create formal invoices, a formal seed, an answer key, a public commitment, or a frozen experiment. The committed implementation is not permission to start the formal evaluation.

## Integration map

| Concern | Existing implementation reused | Handoff 3A-R integration |
| --- | --- | --- |
| Contracts, rules, grounding, validation, behavioral assessment | `contracts.py`, `rules.py`, `grounding.py`, `verification.py`, `behavioral.py` | `ControlledWorkflowRunner` routes assignment-specific inputs through `ManualWorkflow` and `AgentAssistedWorkflow`; preserves initial and reviewed evidence. |
| Generation, matching, allocation and commitments | `evaluation_generation.py`, `matching.py`, `integrity.py` | Reference completeness is checked against each independently authored source invoice. Both content fingerprint paths omit schema-version metadata consistently. Development artifact class is bound to the lifecycle and cannot be promoted. |
| Lifecycle, storage, locking and release | `evaluation_lifecycle.py` | `EvaluationCoordinator` deep-copies, validates and saves each transition as one lifecycle JSON record. Protected and reviewer artifacts, terminal evidence, verification and scored export are fields of this record. |
| Economic reconstruction | Existing measurement, results and economics modules | Locked cases are reconstructed into the existing session structures, then passed through the established Results and economic reconstruction functions. |
| Frozen configuration | Existing freeze candidate and application revision metadata | `evaluation_configuration.py` records source/schema/prompt/model/runtime/requested-versus-observed settings, retry policy, human effort and economics. Unknown runtime observations remain explicitly unavailable. |
| Researcher interface | Existing Streamlit application | Evaluation workspace creates a preparation record, records evidence-backed researcher decisions, and shows lifecycle status and safe export status. Public and demo deployments return before opening evaluation storage. |

## Lifecycle and operator instructions

1. In a local researcher deployment, select **Evaluation (locked)**. Public and demonstration builds report that the workspace is unavailable and cannot create or advance records.
2. Select **Create preparation record**. This records the current protocol document digest only. It does not create invoices, references, a seed, or a commitment.
3. Select each required item in **Record one researcher decision**, enter the researcher identity, rationale, and evidence locator, then save an explicit approval or no-go. A recorded decision does not imply approval by the software.
4. Inspect stage, run class, terminal count, next block, pending prerequisites, and any available evidence exports in the same workspace.
5. Development lifecycle generation/execution/release is exercised through the isolated integration test fixture described below. The ordinary GUI does not presently expose generation, freeze, model suitability, case execution, release, or scoring controls. Formal transitions remain unavailable in this build pending independent acceptance and separate authorization.

There is no CLI command that generates or executes the formal evaluation. No command should be used to bypass the lifecycle coordinator or directly edit lifecycle JSON.

The pre-execution metadata exporter excludes seed and references. The scored reproducibility exporter becomes available only after authorized release, successful commitment verification, and scoring. It then contains protected artifacts as part of the authorized package.

## Configuration and workflow safeguards

The freeze candidate records the repository commit and dirty status, source and schema digests, dependency snapshot, workflow, rules, scoring, behavioral criteria, exposure and matching specifications, generation/allocation versions, prompt digest, model identity, runtime version, requested settings, runtime-confirmed settings, retry limits, human-effort boundaries, economic assumptions, and serialization contract. Requested settings and observed runtime settings are separate. A missing runtime observation is not reported as confirmed.

Before agent execution, the runner checks assigned workflow/case, supplied frozen-configuration identity, model name and digest against the primary/replacement allowlist, timeout, context and seed, implemented temperature/token budget, and prompt digest. Formal execution also requires an observed runtime version matching the frozen record. A valid model output remains provisional; the human must review and submit a separate disposition. Recovery is explicit, bounded by the frozen attempt allowance, and every attempt is persisted before inference.

The coordinator saves each transition as one atomic lifecycle document. This avoids cross-file transactions for the artifacts covered here. A process interrupted during inference leaves an `in_progress` attempt marker; the runner blocks another call and requires explicit technical-failure closure. This is not force-killed process recovery and cannot establish whether the provider completed a request after the client disappeared.

## Reference completeness and protocol issue

Generation validates that every top-level and line-item source field is explicitly represented in the authored reference, including null optional fields, PO, supporting documents, and line ambiguity. Decimal values compare numerically; supporting documents use the existing canonical normalization. Conditional applicability for due date, PO, and supporting documents must be explicit. Source-present conditional values cannot be waived. Representative negative tests remove a line value and invent a PO value.

There is a material protocol composition discrepancy that requires researcher resolution before formal freeze. The current `experiment-protocol.md` describes three top-level categories (routine, discrepancy-signal, exception), with each block having two routine, two exception, and two discrepancy-signal cases; the discrepancy-signal pair consists of one benign and one material case. Handoff 3A-R instead specifies four categories and a per-block composition of 2 routine, 1 benign, 1 material, and 2 exception. The development fixture harness follows the Handoff 3A-R four-category composition. This is software rehearsal only; neither wording is silently substituted for the other.

## Development-fixture rehearsal evidence

`tests/test_evaluation_runtime.py::test_24_case_development_rehearsal_through_workflows_scoring_and_economics` creates its store under pytest's temporary directory and uses only authored development recipes and mocked provider responses. It exercises 24 opaque cases, 12 per workflow, four six-case blocks, pair matching, stratified allocation, reviewer-only single-case access, explicit commitment registration, assigned manual/agent workflows, a failed attempt followed by an approved replacement, terminal technical failure after exhausted attempts, and a preserved initial behavioral deviation followed by human disposition. It then locks all cases, releases the development references, verifies the fixture commitment, scores, reconstructs economics, and checks the reproducibility export.

This is deterministic application/service integration evidence. It is not a human-time study, live-provider test, real-browser rehearsal, or experimental result. Fixture approvals and seed exist only inside the test process/temp storage. No evaluation artifacts are checked into the repository.

## Local protection and limitations

The local store applies restrictive directory/file permissions, atomic replacement, optimistic revision checks, and SHA-256 linkage. This detects certain accidental changes and stale writes. It does not provide independent custody, tamper-proof storage against the local administrator, external timestamping, or evaluator blinding against a person with filesystem access. Formal protected data must be handled under a separately approved custody procedure.

The project has no dependency lockfile. The recorded dependency fingerprint is a snapshot derived from project metadata and selected installed distributions, not a claim of fully locked dependency resolution. Runtime-confirmed Ollama generation settings may be unavailable. Live inference, real-browser full lifecycle, interrupted-process recovery, cross-process race behavior, and all 13 formal researcher decisions remain unverified/pending.

## Validation

Run the complete suite with `.venv/bin/pytest -q`. The integrated fixture test is included in that suite. Compilation/import, Streamlit AppTest, startup, dependency checks, and diff validation results are reported with the commit report; AppTest is not described as browser validation.
