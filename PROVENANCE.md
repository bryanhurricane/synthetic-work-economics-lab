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
- Standalone README, architecture/economics/deployment guides, citation metadata, and this provenance record.

## Excluded material

- Historical researcher practice sessions, exports, local workbench records, logs, caches, and environment files.
- Parent Git history and remote configuration.
- Internal Codex handoff reports, independent acceptance evidence, temporary browser artifacts, and development-only session fixtures.
- Book manuscripts and broader unpublished research documents not needed to operate this laboratory.
- Private Dokimasia implementation material; this repository contains no Dokimasia source dependency. Existing required attribution is retained in NOTICE.
- Credentials, secrets, personal filesystem paths, formal evaluation data, evaluation seeds, answer keys, assignments, or commitments.

## Extraction-specific changes

- Renamed the Python distribution metadata from `synthetic-work-economics` to `synthetic-work-economics-lab`; the import package remains `synthetic_work_economics` and the `swe` command remains unchanged.
- Replaced the broad parent README with standalone purpose, setup, workflow, methodology, reproducibility, and limitation guidance.
- Added standalone architecture, economics, deployment, citation, and provenance documentation.
- Tightened Git and Docker ignore rules for local data and secrets.
- Application and test source are copied from the exact source commit without extraction-specific code changes.

## Independently validated baseline

The source commit passed 272 tests and 12 subtests in the parent repository. The supplied Handoff 2U-R3 acceptance report records browser inspection of source PO visibility, Results, Calculator, actual scenario JSON downloads, and preserved technical-failure/recovery accounting. Those checks establish bounded engineering readiness, not controlled experimental readiness. The report also records a live model response that failed structured-output validation; it is not evidence of successful agent performance.

## Known limitations and pending prerequisites

- Clean installation and validation are performed separately in this companion; results are documented in the handoff report and must not be inferred from the parent baseline.
- No controlled evaluation artifacts are present or generated. Evaluation remains locked.
- Researcher approval of matching/materiality criteria and an explicit model/configuration choice remain separate gates. No freeze is declared.
- Native Windows/Linux operation and Docker/ARM64 execution are not claimed unless independently exercised and recorded.
- Practice references and scripted demonstrations support software validation only. Their timings and outcomes are not experimental findings.
