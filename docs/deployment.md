# Installation and operation

## Python setup

The project metadata requires Python 3.11 or newer. CI has passed automated tests and compile checks with Python 3.11–3.13 on Linux, macOS, and Windows. The exact pins in `requirements-lock.txt` were separately installed and verified on CPython 3.13/macOS. These checks do not establish native installation or full application behavior on every platform. From the repository root:

```bash
python3 -m venv .venv
```

Activate the environment (`source .venv/bin/activate` on macOS/Linux or `.venv\Scripts\Activate.ps1` in Windows PowerShell), then install:

```bash
python -m pip install -r requirements-lock.txt
python -m pip install --no-build-isolation --no-deps -e .
python -m pip check
```

Verify exact pins before launch with `python -c "from synthetic_work_economics.experiments.invoice_processing.dependency_lock import verify_dependency_lock; r=verify_dependency_lock('requirements-lock.txt'); print(r); raise SystemExit(0 if r['verified'] else 1)"`. Start the local application bound to loopback with `python -m streamlit run app.py --server.address=127.0.0.1`. Stop it with Ctrl+C. Run tests with `python -m pytest -q`.

## Local session storage

The default session location is `~/.synthetic-work-economics-lab/workbench`, outside the repository and separate from the parent project's `~/.synthetic-work-economics/workbench`. `SWE_WORKBENCH_DIR` selects a different directory. The lab does not migrate or modify records in the parent project's directory. Keep the lab directory private and back it up according to the researcher's records policy. Do not commit session files or downloaded evidence exports.

Completed decisions are locked. Deletion is restricted to eligible incomplete practice sessions and uses the application's protected deletion path. Do not remove records manually while the workbench is running.

Evaluation lifecycle writes use a same-directory temporary file, flush and synchronize it, then atomically replace the record. POSIX systems apply mode `0600`. On Windows, the application relies on the temporary file's inherited access-control list; it does not claim this is equivalent to POSIX owner-only permissions. Keep the evaluation directory under a Windows account and parent directory whose ACLs restrict access to authorized users.

## Ollama setup

Ollama is optional for Overview, Calculator, Demonstration, and Manual Practice. Agent-assisted Practice uses the endpoint configured by `SWE_OLLAMA_BASE_URL`, defaulting to `http://localhost:11434`.

Install Ollama using its [official download page](https://ollama.com/download) and official platform instructions. Model Manager can read installed inventory and presents explicit model-operation controls. The app does not install or remove a model without user action. No model installation is part of this repository's setup procedure.

Practice settings can request a context window and integer seed. An unset field remains `null`; seed `0` is sent as an explicit configured value. The execution evidence records these as requested options, while effective runtime values remain unavailable unless Ollama confirms them. A seed is configuration metadata, not a guarantee of equal output across models, runtime versions, or hardware.

## Container operation

The Dockerfile runs Streamlit as a non-root user and places session data in `/data/workbench`. Build and run examples are in the root README. The default image base is `python:3.12-slim`.

GitHub Actions run 19 for baseline commit [`6862405`](https://github.com/bryanhurricane/synthetic-work-economics-lab/actions/runs/52297922493) passed all nine Python 3.11–3.13 matrix jobs across Linux, macOS, and Windows and the separate exact-lock CPython 3.13/macOS job. The matrix jobs ran dependency consistency, regression, and compile checks; the exact-lock job also installed and verified the pinned lock. This validates automated checks on those CI runners, not complete operational equivalence. Native installation, browser behavior, Docker runtime, ARM64 container execution, hardware behavior, and live-provider behavior have not been independently verified on every platform. The Dockerfile is included; validate endpoint reachability, storage permissions, and architecture-specific image support on the target system.

## Public and evaluation boundaries

The local Evaluation workspace exposes preparation, decision recording, candidate review, freeze, generation, sealing, commitment registration, controlled execution, reference release, verification, scoring, and export. The lifecycle coordinator validates every transition and the UI requires explicit researcher actions. A clearly labeled software-only fixture lifecycle can be enabled for local acceptance rehearsal with `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1` and mocked model review with `SWE_EVALUATION_MOCK_PROVIDER=1`. That path cannot be promoted to formal research. No formal transition is authorized merely because its control is present.

Publishing this source repository does not operate a public service. Both application restriction flags default off and must be enabled explicitly. `SWE_PUBLIC_MODE=1` selects the application's public-mode behavior: Evaluation and Model Manager are unavailable, practice/session handling uses in-memory application state instead of loading or writing the local workbench store, and model discovery is restricted to names in `SWE_OLLAMA_ALLOWED_MODELS` when that allowlist is configured. `SWE_DEMONSTRATION_ONLY=1` makes Evaluation unavailable and hides Model Manager, but does not itself publish the service or provide authentication. Both modes prevent evaluation lifecycle access before evaluation storage is opened. A clean local install starts with empty local session storage and does not import a researcher's historical records.

Neither flag supplies authentication, authorization, tenant isolation, secure multi-user storage, network controls, monitoring, or a complete hosted-service security architecture. Do not treat a flag as sufficient protection for an internet-accessible deployment. A dependency lock match establishes exact installed package versions for the lock's resolved environment; it does not establish identical wheels or behavior across operating systems.

The accepted Pillow residual risk documented in the [risk register](../RISK_REGISTER.md) and [security disclosure](security.md) is scoped only to the intended local research software release. It does not authorize public hosting, production processing, or multi-user deployment.

The local-only live-provider development rehearsal is separately enabled with `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1` and `SWE_ENABLE_DEVELOPMENT_LIVE_PROVIDER=1`. It requires a loopback Ollama endpoint and exact installed model digests; it never downloads a model. Its generated records are labeled `development_fixture` and cannot be promoted to formal evaluation. Keep both flags unset outside local researcher-led software validation.
