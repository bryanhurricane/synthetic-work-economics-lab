# Handoff 3A-R2 implementation report

## Scope and decisions

Baseline reviewed: `4a9e6301286b17cd327b3726795e469381089d73`. This implementation integrates the researcher-facing lifecycle controls with the existing `EvaluationCoordinator`, `EvaluationStore`, and `ControlledWorkflowRunner`. It clarifies the three top-level/four operational-category hierarchy and preserves the planned 24 cases, 12 per workflow, and ABBA allocation. It adds no new research hypothesis or scoring formula.

Lifecycle controls for preparation, decision approval, configuration freeze, recipe generation/sealing, commitment registration, controlled execution, lock, reference release, verification, scoring, and export are available at their corresponding lifecycle stages. The coordinator remains authoritative for prerequisites. Formal transitions were not performed. Recipe validation was tightened to reject a material-discrepancy reference with no explicitly authored discrepancy exposure. Development-fixture approval-shaped records remain labelled automation and cannot be interpreted as researcher decisions.

The reviewer execution route now accepts a formal run only after its authorized lifecycle transitions. Formal inference requires the exact frozen Ollama model identifier and digest in the local inventory. Mock execution is restricted to development fixtures. This is implementation availability, not research authorization.

Dependency reproducibility uses the existing packaging workflow and `requirements-lock.txt` (39 exact pins). The lock is bound into candidate frozen configuration, verified against the active interpreter, and checked by CI. It has no platform wheel hashes; the validated environment is CPython 3.13 on macOS arm64.

## Validation

Commands run from the repository root:

| Check | Result |
| --- | --- |
| `.venv/bin/pytest -q` | 294 tests and 12 subtests passed. |
| `.venv/bin/pytest -q tests/test_evaluation_generation.py tests/test_evaluation_runtime.py tests/test_workbench_app.py::WorkbenchApplicationTests::test_streamlit_app_test_reviewer_controls_retain_and_score_fabricated_optional_po` | 17 passed. |
| `.venv/bin/python -m compileall -q app.py src tests` | Passed. |
| Package import and decision inventory | Passed; 13 configured researcher decisions imported. |
| `.venv/bin/python -m pip check` | Passed; no broken requirements. |
| `verify_dependency_lock('requirements-lock.txt')` | Passed; 39 pins, no mismatches, CPython 3.13.0/macOS 27.2.1 arm64. |
| `git diff --check` | Passed. |

The suite includes complete service/coordinator development-fixture lifecycle coverage, lifecycle and restart tests, an AppTest reviewer-route regression for initial agent execution/timeout/replacement/human disposition/technical failure, and generation blinding/tier/reference checks. AppTest is application-level simulation, not browser evidence.

## Browser observation and limitation

A loopback-only Streamlit process used isolated storage under `/private/tmp`, with development fixture and mock-provider flags enabled. Headless Chrome rendered the actual Evaluation workspace. I observed the locked startup screen, the isolated development-fixture gate, and a started development fixture at `Controlled Execution` with its first frozen manual assignment. The browser also showed the displayed workflow/block position and commitment metadata control.

The browser automation could not reliably update Streamlit's controlled identity input, so no case submission or full browser lifecycle is claimed. The existing `docs/handoff-3a-r2-evidence/development-reviewer.png` is an earlier development-only reviewer screenshot; it is not evidence of completion, scoring, or the full lifecycle. No new screenshots of blocking, all four blocks, final locking, or post-verification export were captured. Therefore the required real-browser 24-case sequence, negative browser controls, and requested screenshot set remain incomplete.

The provider was mocked. Ollama was not available for live execution. No forced process-kill rehearsal, Windows/Linux native install, Docker runtime, or ARM64 container execution was performed here. The prior clean isolated environment installation evidence remains limited to its recorded macOS environment; CI has been added but no remote workflow result is claimed.

## Research and artifact boundary

The browser-created record was explicitly `development_fixture` and stored only in the temporary path above. The formal evaluation population, evaluation seed, answer key, and formal/public commitment were not created or accessed. No researcher methodology decisions were recorded. Formal freeze, formal generation, formal controlled execution, and reference release were not triggered. Practice/session records and the parent research repository were not modified.

The actual 13 methodology decisions, approved values, model/digest/runtime, independent custody process, interruption policy, and release authorization remain researcher decisions. A local SHA-256 commitment does not establish independent custody. No formal evaluation or article findings may be inferred from these checks.

## Readiness determination

**Readiness cannot be established because essential verification remains incomplete.** The application and coordinator checks pass, and the researcher lifecycle controls are integrated, but the mandatory full browser-driven 24-case development-fixture rehearsal and screenshots were not completed. Independent final pre-freeze acceptance should remain pending until that browser gate is completed and the researcher has reviewed the outstanding methodology and custody decisions. This implementation does not authorize freezing or beginning the actual evaluation.
