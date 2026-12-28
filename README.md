# Synthetic Work Economics Lab

**From Generated Output to Accepted Work: A Small Experiment in the Economics of Agentic Workflows**

> **Research status: Pre-release**
>
> This laboratory is an open, independently developed research environment for exploring the economics of dependable agent-assisted work. The practice workflows, illustrative calculator, and assurance mechanisms are available for exploration, reproduction, and community feedback.
>
> The controlled experiment has not been executed, and this repository contains no formal experimental findings. An automated 24-case development-fixture rehearsal completed with live local Gemma 3 4B inference; it validated software workflow and lifecycle behavior, not human performance or comparative economics. Behavioral assessments were incomplete, reviewer timing was interrupted, and complete workflow economics remain unavailable. See the readiness checklist for the limits and remaining acceptance work.

This initial software release provides the laboratory, practice workflows, and reproducibility tools. A later research-evidence release may follow only after authorized controlled execution and analysis; this software release does not contain or announce experimental findings.

The primary economic research question is: **Under what conditions does an agent-assisted workflow produce dependable work more economically than a manual alternative?** The open architectural research question is: **What level of model capability is sufficient to produce dependable outcomes within a specified assurance environment?** The laboratory supports investigation of both questions; neither has a finding asserted here.

The terms describe distinct stages and outcomes. A **generated output** is a model response, whether usable or not. An **approved invoice** is one receiving the human Accept disposition; this count does not imply correctness. A **correctly approved invoice** is an accepted invoice that post-submission reference scoring finds correct. A **correctly dispositioned invoice** is either a correctly approved invoice or a correctly escalated invoice. A fluent model response alone establishes none of these outcomes. The laboratory keeps extraction, deterministic validation, human disposition, reference scoring, measured effort, compute, and financial exposure visible as separate evidence.

## Quick start

Clone the standalone repository and enter its directory:

```bash
git clone https://github.com/bryanhurricane/synthetic-work-economics-lab.git
cd synthetic-work-economics-lab
```

The project metadata requires Python 3.11 or newer. GitHub Actions has validated the test and compile jobs on Python 3.11–3.13 across Linux, macOS, and Windows. The exact dependency lock was separately verified on CPython 3.13 / macOS; this does not establish identical binary wheels across platforms. Create and activate a virtual environment:

```bash
python3 -m venv .venv
```

Activate it:

```bash
# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.venv\Scripts\Activate.ps1
```

Install the exact locked workbench and test dependencies, install this source tree without resolving a second dependency set, verify the environment, and start the workbench:

```bash
python -m pip install -r requirements-lock.txt
python -m pip install --no-build-isolation --no-deps -e .
python -m pip check
python -m streamlit run app.py --server.address=127.0.0.1
```

Open the local URL printed by Streamlit. Stop the server with **Ctrl+C** in its terminal. By default, session records are kept outside the repository at `~/.synthetic-work-economics-lab/workbench`, separate from the parent project's `~/.synthetic-work-economics/workbench` records. Set `SWE_WORKBENCH_DIR` to choose another local directory. The lab does not migrate or modify records in the parent project's directory. Do not put personal session records in this repository.

## Explore the laboratory

- **Overview** explains the research question, measurement boundaries, and workflow path.
- **Economics Calculator** includes a published illustrative example, hypothetical workflow scenarios, sensitivity analysis, and read-only recorded-session analysis. Practice and Results also provide session-linked sensitivity views after evidence is available. All scenarios are hypothetical, preserve the recorded baseline, and do not establish assurance, causal effects, or realized savings. Scenario exports are separate from session evidence.
- **Demonstration** walks through authored synthetic invoices with prerecorded recommendations. It does not make a live model request.
- **Practice** supports manual review and agent-assisted review. Both use the same source invoices and final Accept/Escalate boundary. A model recommendation is provisional; the human reviewer decides.
- **Results** reconstructs recorded practice, including attempts, failures, recoveries, active human effort, costs, correctness, exposure, and evidence exports.
- **Model Manager** can inspect the configured Ollama service and its installed models. Model installation and removal require explicit user action and are unavailable when the workbench's safety conditions are not met.
- **Evaluation** has a researcher readiness workspace and a gated lifecycle interface for preparation, methodology decisions, configuration review, generation, commitment registration, controlled execution, release, verification, scoring, and export. Each transition is validated by the lifecycle coordinator. Development fixtures remain separate from formal research and are not findings. Public and demonstration deployments cannot access this workspace.

## Ollama and local models

The Calculator, Overview, and prerecorded Demonstration work without Ollama. Agent-assisted Practice requires an Ollama service configured at `SWE_OLLAMA_BASE_URL`; the default is `http://localhost:11434`.

Install Ollama using its [official downloads](https://ollama.com/download) and OS-specific instructions. The application does not install Ollama, start its service, or download models automatically. Use Model Manager or Ollama's own tools to manage a model only when you choose to do so. No model weights are included in this repository.

Practice runtime settings can explicitly set a context window and seed; a configured seed of `0` is preserved. Ollama's records do not confirm effective values for these settings, so requested values remain distinct from runtime-confirmed settings. For an isolated controlled-workspace development check, start the app with `SWE_ENABLE_DEVELOPMENT_FIXTURE_UI=1` and `SWE_ENABLE_DEVELOPMENT_LIVE_PROVIDER=1`. The local Evaluation workspace then allows an explicit installed-model and digest selection. This creates only a `development_fixture` run and makes no model downloads. It is not a formal model approval or experimental run.

The software-only development rehearsal completed all 24 assigned fixtures in the protocol's ABBA block order, with 12 cases per workflow and 12 live Gemma 3 4B attempts. Streamlit AppTest exercised case entry, review, and lifecycle controls; Chrome verified the scored workspace and downloaded the reproducibility export. The scripted reviewer left one model-added line uncorrected, resulting in one incorrect escalation against the development reference. All 12 behavioral assessments were marked incomplete. Interrupted scripted timer intervals left total workflow cost and cost per correctly dispositioned outcome unavailable. These are software-validation observations, not human-workflow measurements or formal experimental findings. The rehearsal did not access or modify the separate formal preparation record.

Token prices and local compute allocations are optional economic assumptions. They are not provider invoices. Unknown telemetry remains unknown, and a configured zero remains distinct from an unavailable value.

## Dependency lock and verification

`requirements-lock.txt` pins exact resolved versions for the workbench, test, and packaging environment. Verify the lock against the active interpreter with:

```bash
python -c "from synthetic_work_economics.experiments.invoice_processing.dependency_lock import verify_dependency_lock; result = verify_dependency_lock('requirements-lock.txt'); print(result); raise SystemExit(0 if result['verified'] else 1)"
```

The lock file digest and active environment match are included in a frozen-configuration candidate. A changed lock or installed package version blocks controlled execution. The lock was produced on macOS arm64 with CPython 3.13 and does not pin platform wheel hashes; cross-platform binary identity is not claimed.

Current advisory status and the accepted local-release Pillow residual risk are documented in [Security and dependency status](docs/security.md) and the [risk register](RISK_REGISTER.md).

## Docker

The repository includes a Dockerfile and a persistent `/data/workbench` volume. A basic local launch is:

```bash
docker build -t synthetic-work-economics-lab .
docker run --rm -p 127.0.0.1:8501:8501 \
  -v swe-workbench:/data/workbench \
  -e SWE_OLLAMA_BASE_URL=http://host.docker.internal:11434 \
  synthetic-work-economics-lab
```

Docker Desktop provides `host.docker.internal` on macOS and Windows. On Linux, host access may require `--add-host=host.docker.internal:host-gateway`. Ollama runs separately from this container. The latest verified CI run before this documentation update, for baseline [`6862405`](https://github.com/bryanhurricane/synthetic-work-economics-lab/actions/runs/52297922493), passed all nine Python 3.11–3.13 Linux, macOS, and Windows matrix jobs and the separate exact-lock CPython 3.13/macOS job. Each ran the regression suite and compile checks; the lock job also verified the exact lock and dependency consistency. CI does not establish complete operational equivalence: native installation, browser behavior, Docker runtime, ARM64 execution, hardware behavior, and live-provider behavior have not been independently verified across every platform. Cross-platform wheel identity is not claimed.

Local commands bind Streamlit to loopback. Publishing this source repository is not the same as operating a publicly accessible service. `SWE_PUBLIC_MODE` and `SWE_DEMONSTRATION_ONLY` are explicit application configuration flags and default off. `SWE_PUBLIC_MODE=1` selects the application's public-mode restrictions, including in-memory session handling, unavailable evaluation and model management, and an installed-model allowlist when `SWE_OLLAMA_ALLOWED_MODELS` is configured. `SWE_DEMONSTRATION_ONLY=1` makes Evaluation unavailable and removes Model Manager from the workspace navigation; it does not itself expose the app to a network or provide authentication. These flags are behavior switches, not a hosted-service security architecture. Any service accessible to other users needs separately designed and reviewed network, identity, authorization, tenant-isolation, storage, and operational controls. The accepted Pillow residual risk applies only to the intended local research software environment, not a publicly hosted or production service.

## Research method and boundaries

Practice is for workflow exploration, interface validation, and local measurement. It does not estimate human performance or establish comparative model capability. The controlled protocol describes a planned 24-invoice population, 12 cases per workflow, category composition, matching, execution order, scoring, and evidence safeguards. No evaluation invoices, seed, answer key, assignments, or commitment are included here.

The implementation keeps distinct measures for:

- Extracted and final material-field correctness.
- Deterministic validation and source grounding.
- Accept/Escalate disposition correctness, including correct escalation.
- Verification effectiveness and behavioral findings.
- Human effort, provider execution, tokens, duration, and inference-cost completeness.
- Workflow cost, cost per outcome, and financial exposure.

Reference agreement is not independent operational assurance. Financial exposure is reported separately from workflow cost and is not realized loss. The researcher reports completion of the thirteen methodology decisions; this development rehearsal did not access or verify their formal preparation records. Its own behavioral assessments remained incomplete. No methodological freeze has been declared.

See [the pre-execution experiment protocol](docs/experiment-protocol.md) for the governing design. See [the lab architecture](docs/architecture.md), [economic measurement guide](docs/economics.md), and [deployment guide](docs/deployment.md) for implementation and operating details.

## Visual tour

The Overview and two-way heatmap images below show the current rendered application using synthetic illustrative data. They are software interface examples, not controlled findings.

![Rendered Laboratory Overview showing the research question and measurement boundaries](docs/images/overview.png)

*Laboratory Overview. Illustrative software interface; no experimental result is shown.*

![Rendered two-way sensitivity heatmap with modeled outcome rate and review expenditure](docs/images/two-way-sensitivity-heatmap.png)

*Two-way sensitivity heatmap. Scenario values are illustrative assumptions, not predictions or findings.*

The [provider extension proposal](docs/provider-extension.md) discusses possible future hosted-model support. It is not implemented and is not part of the current experiment.

For researcher preparation and reproducibility procedures, see the [formal evaluation readiness checklist](docs/formal-evaluation-readiness-checklist.md). The checklist does not authorize a formal run.

## Reproducibility and contributions

Run the complete automated suite with:

```bash
python -m pytest -q
```

The suite uses synthetic fixtures and mocked provider responses. Passing tests are software checks, not live-model validation or controlled experimental results. Session evidence can be downloaded from Results; inspect the source session and its assumptions before interpreting a derived export.

Defect reports and proposed changes should include a reproducible synthetic case, expected behavior, observed behavior, and the relevant measurement or safety boundary. See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidance.

## License and citation

The software is licensed under Apache 2.0; see [LICENSE](LICENSE) and [NOTICE](NOTICE). Citation metadata is in [CITATION.cff](CITATION.cff).

**Recommended citation:** Hill, B. J. (2026). *Synthetic Work Economics Lab* ([v0.1.0](https://github.com/bryanhurricane/synthetic-work-economics-lab/tree/v0.1.0)) [Software]. Zenodo. [https://doi.org/10.5281/zenodo.25718266](https://doi.org/10.5281/zenodo.25718266)

The [version-specific Zenodo record](https://zenodo.org/records/25718266) archives v0.1.0. The [concept DOI](https://doi.org/10.5281/zenodo.25718265) resolves to the software's version family.
