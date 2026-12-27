# Formal evaluation readiness checklist

**Status: implementation candidate; independent acceptance and researcher decisions are still required.** Handoff 3A-R2 adds the researcher-facing preparation workspace and a development-fixture path. The formal freeze, formal population generation, formal commitment publication, and controlled research execution remain unauthorized and disabled in this build.

| Gate | Current status | Evidence / remaining work |
| --- | --- | --- |
| Population hierarchy | Researcher clarification integrated | Three top-level categories and four operational types are defined in `experiment-protocol.md`, manifest validation, generated metadata, and scored aggregation. The planned 24-case composition remains unchanged. |
| 24-case lifecycle | Development rehearsal available | `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1` enables an isolated `development_fixture` path; provider behavior is mocked when `SWE_EVALUATION_MOCK_PROVIDER=1`. It cannot be promoted to a formal run. |
| Researcher decisions | 13-item approval workspace integrated | Each record includes proposal, consequence, references, current status, approved value, actor, and time. No real decision is pre-approved by this software. |
| Dependency reproducibility | Exact version lock integrated | `requirements-lock.txt` and `dependency_lock.verify_dependency_lock` verify the active interpreter. Lock validation has been run on CPython 3.13 / macOS arm64. Other platforms, Python versions, and wheel hashes are not verified. |
| Configuration review | Candidate inspection integrated | The UI verifies the dependency lock and displays a configuration draft when required approved values and an observed installed Ollama model are available. Runtime-unconfirmed values stay unavailable. Formal freeze is disabled in this handoff. |
| Generation and reference protection | Development path integrated | Development-only fixtures are sealed in restricted local storage. The reviewer interface receives one assigned source invoice and assignment metadata; references and category labels are withheld until the release gate. Formal recipe generation is absent. |
| Controlled execution | Researcher-facing development path integrated | Assignment, workflow, block, progress, reviewer input, deterministic verification, agent mock, reviewer disposition, authorized recovery, technical failure, and terminal locking use the existing coordinator and runner. |
| Interruption and recovery | Guarded recovery and checkpoints integrated | Active-case checkpoints and attempt records persist. A restored active human timer is marked interrupted and elapsed completeness becomes unavailable. Forced process-kill behavior and independent custody are not established by local tests. |
| Scoring and economics | Existing scorer and reconstruction reused | Scoring occurs only after authorized reference release and commitment verification. Technical-failure expenditure remains in reconstruction without disposition credit. Category summaries are included at both hierarchy levels. |
| Public/demo restrictions | Preserved | Public and demonstration deployments return before evaluation storage is opened. Development controls are local-only and feature-flagged. |
| Browser acceptance | Automated application checks pass; real-browser 24-case gate pending | AppTest is not browser validation. The full real-browser run must be independently rehearsed and recorded before acceptance. |
| Formal readiness | Not established | Independent acceptance, the remaining researcher decisions, actual model/runtime approval, custody procedure, and separately authorized formal steps remain outstanding. |

## Researcher preparation

1. Create and activate a clean Python virtual environment using the commands in `README.md`.
2. Install `requirements-lock.txt`, install the source tree with `pip install --no-build-isolation --no-deps -e .`, run `pip check`, and run the documented dependency verification command.
3. Start with `streamlit run app.py`. Confirm that Ollama is available at the administrator-configured `SWE_OLLAMA_BASE_URL` and inspect installed models in Model Manager. Do not treat an installed model as suitable until practice results and execution evidence have been reviewed.
4. Open **Evaluation (locked)** and create a preparation record. Read each of the 13 decisions, its referenced protocol or implementation, and its operational consequence. Record an explicit approve or no-go with your identity, rationale, evidence locator, and approved value where needed. Saving a development fixture approval is not researcher approval.
5. Review the candidate configuration only after its required approved values and installed model identity exist. Check exact versions with the dependency verifier; requested settings and runtime-confirmed settings are separate.

## Local software rehearsal

The development rehearsal is only for interface and coordinator acceptance. In a dedicated local process, set `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1` and `SWE_EVALUATION_MOCK_PROVIDER=1`, then start Streamlit. In the Evaluation workspace, choose **Start 24-case development-fixture rehearsal**. The helper records a distinct development run and uses a fixed development-only seed and authored fixture references. Do not treat the UI's fixture automation as methodology approval or a formal run.

Assignments are shown in their recorded block order. Begin or resume the assigned case, complete the displayed manual task or select an explicitly authorized development mock model, inspect deterministic validation, and submit one final Accept/Escalate outcome. A timeout can be closed as technical failure or recovered with a permitted replacement. Once all cases are terminal, use the explicit lock action. The development-only path then supports commitment registration, release, verification, scoring, and JSON reproducibility export. This path must never be used for the actual experiment.

## Future formal sequence

The future authorized sequence is: researcher-approved configuration → explicit freeze → authorized generation and sealed protected references → aggregate validation → commitment export and separately evidenced publication → commitment registration → explicit execution start → assigned blocks and locked case outcomes → terminal coverage review → separately authorized reference release → commitment verification → scoring → Results/Calculator review → reproducibility export. This implementation handoff does not enable formal freeze, formal generation, commitment publication, or formal execution. No command or UI workaround should be used to bypass those gates.

Before any formal action, independently review the protocol, all decision records, the exact dependency environment, model digest and runtime evidence, retry/stopping rules, human timing boundaries, reference completeness, matching, behavioral criteria, exposure assumptions, custody/blinding, and restart procedures. A local SHA-256 commitment does not prove independent custody.
