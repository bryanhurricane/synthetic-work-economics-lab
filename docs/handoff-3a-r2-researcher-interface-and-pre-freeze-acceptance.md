# Handoff 3A-R2 implementation report

## Scope and boundary

Baseline reviewed: `5cb5ac445d20d497f6fc760e03946358e88d2627`. This change implements the approved category hierarchy, researcher-facing evaluation workspace, dependency lock, and development-only UI integration. It does not freeze a formal configuration, create a formal evaluation population or seed, publish a formal commitment, or run controlled research.

All observed evaluation artifacts in this handoff were `development_fixture` records in isolated temporary storage. The local browser used mocked model behavior. The parent research repository and its session records were not used or modified.

## Integration decisions

- The protocol now names three top-level categories—Routine (8), Discrepancy signals (8), and Exceptions (8)—and four operational types: Routine (8), benign variation (4), material discrepancy (4), and exception (8). Each retains a 4/2/2/4 manual and agent split as specified, 12 cases per workflow, the original ABBA allocation, and three expected Accept plus three expected Escalate outcomes per block.
- `DatasetManifest` records the top-level parent for each operational category. Older manifests may derive that mapping from their existing operational category values. Validation checks both levels, the parent-child mapping, and presentation-position uniqueness within each workflow/block. Scored output aggregates both levels.
- The approval workspace reuses `EvaluationCoordinator` and exposes the existing 13 decisions with proposal, consequence, documentation reference, current status, approved value, and provenance. A development run labels automated approval-shaped records explicitly as fixture data, never as researcher approval.
- The controlled reviewer workspace uses `ControlledWorkflowRunner`, one assigned source invoice at a time, existing manual/agent workflow behavior, deterministic checks, preserved attempts, bounded recovery, terminal failure, and case locking. Formal freeze, formal recipes/generation, public commitment publication, and formal execution remain disabled under this assignment's authorization boundary.
- `requirements-lock.txt` contains 39 exact package pins resolved for CPython 3.13 on macOS arm64. Its digest and observed versions are included in the candidate frozen configuration; a mismatch blocks candidate collection. The lock does not contain wheel hashes and does not establish cross-platform binary identity.
- A restored active review timer is checkpointed as interrupted; saved active effort remains, while elapsed completeness becomes unavailable. Ordinary lifecycle transitions continue to use their existing atomic store and revision checks.

## Validation evidence

Commands run from the standalone laboratory root:

| Command | Result |
| --- | --- |
| `.venv/bin/pytest -q` | **286 passed, 12 subtests passed**. |
| `.venv/bin/pytest -q tests/test_evaluation_runtime.py::test_24_case_development_rehearsal_through_workflows_scoring_and_economics` | **1 passed**. This is a complete service/coordinator development-fixture rehearsal with mocked execution, not browser interaction. |
| `.venv/bin/pytest -q tests/test_workbench_app.py::WorkbenchApplicationTests::test_evaluation_workspace_can_start_isolated_development_fixture_run tests/test_evaluation_runtime.py::test_dependency_lock_exact_versions_verify_and_detect_drift` | **2 passed**. These use Streamlit AppTest, not a browser. |
| `.venv/bin/python -m compileall -q app.py src tests` | Passed. |
| `.venv/bin/python -c 'import app; import synthetic_work_economics.experiments.invoice_processing as invoice; print(len(invoice.RESEARCH_DECISIONS))'` | Passed; import reports 13 decisions. |
| `.venv/bin/python -m pip check` | No broken requirements. |
| `verify_dependency_lock("requirements-lock.txt")` in project `.venv` | **Verified**, 39 pins, no mismatches, macOS arm64. |
| Clean temporary venv: `python3 -m venv /private/tmp/swe-h3ar2-clean-venv`; `pip install -r requirements-lock.txt`; `pip install --no-build-isolation --no-deps -e .`; `pip check`; lock verification | **Passed**. The first isolated editable-install attempt without `--no-build-isolation` could not fetch build dependencies under sandbox network restrictions. Using the locked build backend succeeded and is now the documented command. |
| `git diff --check` | Passed after final code, test, and documentation changes. |

### Browser observation

Headless Chrome connected to the local Streamlit server on port 8766 with isolated temporary workbench/evaluation directories, `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1`, and `SWE_EVALUATION_MOCK_PROVIDER=1`. I navigated to the Evaluation workspace, started a 24-case `development_fixture` run, began the first frozen manual assignment, started its review timer, and observed its synthetic source invoice and deterministic-check interface. I also observed the explicit Accept/Escalate selection and reason-code control. The page withheld category, matching, and reference feedback.

This was genuine browser interaction, not AppTest, but it did **not** complete and score all 24 cases in the browser. The browser run is therefore partial acceptance evidence. The screenshot at [development-reviewer.png](handoff-3a-r2-evidence/development-reviewer.png) shows only a development fixture's disposition control; it contains no reference answer. No screenshot of final scoring or a complete 24-case browser lifecycle is claimed.

The first temporary Streamlit process used its default bind and printed network/external URLs. I stopped it and restarted the temporary server bound to `127.0.0.1`; the follow-up process is loopback-only. The exposed interval contained only the isolated development fixture. No formal data or historical researcher records were present. This is recorded as a browser-validation process limitation; future acceptance runs should bind loopback from startup.

No live Ollama execution was performed. Provider behavior in the full lifecycle test and local UI run was mocked. No forced process-kill validation was performed.

## Remaining researcher decisions and limitations

- The 13 actual researcher decisions remain for the researcher to record in a formal preparation record. Automated development-fixture approval-shaped records are explicitly non-research data.
- Formal freeze, formal generation, formal commitment publication, and formal controlled execution remain disabled. The interface prepares and displays a candidate but does not provide an authorized formal freeze path in this handoff.
- The required real-browser 24-case acceptance—including representative acceptance blocking, agent timeout/recovery, technical-failure closure, all four blocks, 24 locked outcomes, reference release, verification, scoring, and reproducibility export—was not completed. The service-level rehearsal covers a full 24-case lifecycle; it is not a substitute for that browser gate.
- No independent custody, cross-process forced-kill recovery, live provider suitability, Windows/Linux install, Docker or ARM64 container runtime was verified. The lock has exact pins but no hashes for native wheels.
- The scored Evaluation workspace presents the existing economics reconstruction and category summaries. Broader Calculator scenario exploration remains in the general Economics Calculator workspace rather than being duplicated inside Evaluation.

## Readiness determination

**Readiness cannot be established because essential verification remains incomplete.** The code and service-level lifecycle are ready for independent acceptance review, but this handoff's required full browser lifecycle and screenshots were not completed. Do not freeze or begin the actual evaluation until independent acceptance and separate researcher authorization.
