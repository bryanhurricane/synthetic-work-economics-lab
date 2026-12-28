# Repository provenance

## Source lineage

- **Parent repository:** `https://github.com/bryanhurricane/synthetic-work-economics`
- **Exact extraction source commit:** `279c9691e06f008b638656ebaeecb07dd2134830`
- **Extraction date:** 2026-12-26
- **Parent state at extraction:** clean working tree; `main` matched `origin/main` at the source commit.
- **History:** this companion starts a new Git history. Parent `.git` metadata and commit history are not included.

## Development assistance

ChatGPT and Codex assisted with design, implementation, testing, documentation, and drafting, alongside other AI-assisted reviews. Bryan J. Hill is the author and remains responsible for research decisions, methodology, and interpretation. AI-assisted development and review do not constitute independent validation or experimental evidence.

## Included components

- Streamlit application and the complete `synthetic_work_economics` package, including provider abstractions, Ollama management, economic calculations, reporting, invoice contracts, rules, grounding, scoring, behavioral evidence, measurement, and persistence.
- All tracked automated tests from the source revision.
- Authored synthetic invoice inputs and practice reference answers, the scenario example, and JSON schemas.
- Docker configuration, Streamlit theme, Python project metadata, Apache 2.0 license, and applicable NOTICE.
- The governing pre-execution experiment protocol.
- Standalone README, architecture/economics/deployment guides, researcher readiness checklist, security status, citation metadata, and this provenance record.

## Excluded material

- Historical researcher practice sessions, exports, local workbench records, logs, caches, and environment files.
- Parent Git history and remote configuration.
- Internal Codex handoff reports, independent acceptance evidence, temporary browser artifacts, and development-only session fixtures.
- Book manuscripts and broader unpublished research documents not needed to operate this laboratory.
- Private Dokimasia implementation material; this repository contains no Dokimasia source dependency. Existing required attribution is retained in NOTICE.
- Credentials, secrets, personal filesystem paths, formal evaluation data, evaluation seeds, answer keys, assignments, or commitments.

## Extraction and subsequent standalone changes

- Renamed the Python distribution metadata from `synthetic-work-economics` to `synthetic-work-economics-lab`; the import package remains `synthetic_work_economics` and the `swe` command remains unchanged.
- Replaced the broad parent README with standalone purpose, setup, workflow, methodology, reproducibility, and limitation guidance.
- Added standalone architecture, economics, deployment, citation, and provenance documentation.
- Tightened Git and Docker ignore rules for local data and secrets.
- At extraction, application and test source were copied from the exact source commit without extraction-specific code changes; subsequent standalone maintenance is recorded separately in Git history.
- Subsequent standalone maintenance gave the lab a separate default session directory (`~/.synthetic-work-economics-lab/workbench`) and added a regression test; it does not read, migrate, or modify the parent's session directory.
- This pre-release review added the research-status notice and contribution guidance. No scoring, economic formula, matching, or materiality rule changed.

## Historical baseline and current software validation

The source commit passed 272 tests and 12 subtests in the parent repository. The 273-test companion count recorded before Handoff 3C is a historical snapshot. The Handoff 3C clean-environment suite passed 294 tests and 12 subtests.

For baseline commit [`89553d4`](https://github.com/bryanhurricane/synthetic-work-economics-lab/actions/runs/52232696218), GitHub Actions passed all nine Python 3.11–3.13 jobs on Linux, macOS, and Windows, and the exact-lock CPython 3.13 / macOS job. These jobs ran the regression suite and compile checks; they do not verify native deployment or identical wheels across platforms.

An automated 24-case development-fixture rehearsal then completed with live local Gemma 3 4B inference: 12 cases per workflow in ABBA block order, with one model attempt for each agent-assisted case. AppTest exercised the production reviewer and lifecycle UI. Headless Chrome verified the scored workspace and downloaded the reproducibility export. The rehearsal was scripted software validation, not a human-workflow evaluation. The scripted reviewer left a model-added line uncorrected in one case, producing one incorrect escalation against the development reference. All 12 behavioral assessments were incomplete, reviewer timing included interrupted intervals, and complete workflow economics were unavailable. Rehearsal artifacts remain outside the repository. None of these observations are formal experimental findings.

## Known limitations and pending prerequisites

- Docker execution and native Windows/Linux deployment are not verified in this companion environment. CI test and compile success does not establish native deployment. ARM64 Docker execution is not claimed.
- No formal evaluation artifacts are present or generated. Evaluation lifecycle actions remain coordinator-gated; this repository state does not represent an authorized freeze or run.
- The researcher reports that all thirteen methodology decisions are complete. The development rehearsal did not access or modify the separate formal preparation record; its incomplete behavioral assessments do not verify those approvals. No freeze is declared.
- Practice references, scripted demonstrations, and the development rehearsal support software validation only. Their scripted timings and outcomes are not experimental findings. The one uncorrected extra model-added line requires additional reviewer-path validation before treating the rehearsal as an acceptance pass.

## Standalone maintenance note

The source-lineage section above describes the extraction boundary. Internal handoff reports, development screenshots, and implementation-planning files have been removed from the current release-candidate tree after a checksum-verified archive was created and retained separately by the project custodian. No formal population or research evidence is stored here.
