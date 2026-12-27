# Repository provenance

## Source lineage

- **Parent repository:** `https://github.com/bryanhurricane/synthetic-work-economics`
- **Exact extraction source commit:** `279c9691e06f008b638656ebaeecb07dd2134830`
- **Extraction date:** 2026-12-26
- **Parent state at extraction:** clean working tree; `main` matched `origin/main` at the source commit.
- **History:** this companion starts a new Git history. Parent `.git` metadata and commit history are not included.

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
- Application and test source are copied from the exact source commit without extraction-specific code changes.
- Subsequent standalone maintenance gave the lab a separate default session directory (`~/.synthetic-work-economics-lab/workbench`) and added a regression test; it does not read, migrate, or modify the parent's session directory.
- This pre-release review added the research-status notice and contribution guidance. No scoring, economic formula, matching, or materiality rule changed.

## Historical baseline and current software validation

The source commit passed 272 tests and 12 subtests in the parent repository. The 273-test companion count recorded before Handoff 3C is a historical snapshot. The Handoff 3C clean-environment suite passed 294 tests and 12 subtests. AppTest coverage exercises the Overview, Calculator, Demonstration, practice workflows, Results, and session-management paths. Headless Chrome rendered the Overview and the captured page was inspected. No successful live-provider run is claimed. These checks establish bounded software validation, not controlled experimental readiness.

## Known limitations and pending prerequisites

- Docker execution and native Windows/Linux operation are not verified in this companion environment. ARM64 Docker execution is not claimed.
- No formal evaluation artifacts are present or generated. Evaluation lifecycle actions remain coordinator-gated; this repository state does not represent an authorized freeze or run.
- Researcher approval of matching/materiality criteria and an explicit model/configuration choice remain separate gates. No freeze is declared.
- Practice references and scripted demonstrations support software validation only. Their timings and outcomes are not experimental findings.

## Standalone maintenance note

The source-lineage section above describes the extraction boundary. Internal handoff reports, development screenshots, and implementation-planning files have been removed from the current release-candidate tree after a checksum-verified archive was created and retained separately by the project custodian. No formal population or research evidence is stored here.
