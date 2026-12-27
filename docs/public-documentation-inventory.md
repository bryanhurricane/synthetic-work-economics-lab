# Proposed public documentation inventory

This is a pre-publication planning record. It does not publish a release, create a DOI, or declare the experiment frozen. Any later public package should be assembled from an explicitly reviewed source revision.

## Reproducibility and operating materials

- `README.md`: purpose, setup, practice boundaries, and limitations.
- `LICENSE`, `NOTICE`, and `CITATION.cff`: licensing, attribution, and citation metadata.
- `docs/experiment-protocol.md`: governing pre-execution methodology.
- `docs/architecture.md`, `docs/economics.md`, and `docs/deployment.md`: implementation and operating documentation.
- `docs/formal-evaluation-readiness-checklist.md`: gates and researcher preparation, after current status is reviewed.
- `schemas/`, `practice/invoice_processing/`, and `src/`: contracts, authored practice materials, and implementation.
- `tests/`, `pyproject.toml`, `requirements-lock.txt`, Docker files, and CI workflow: reproducibility and software assurance evidence.
- Post-execution raw and derived research artifacts, only after separate authorization, scoring, commitment verification, privacy review, and an explicit publication decision.

## Internal development material to exclude from a public reproducibility package by default

- `docs/handoff-*.md` and other internal implementation task records.
- Independent sandbox acceptance reports, proposed patches, and review correspondence.
- `docs/handoff-3a-r2-evidence/` screenshots and temporary browser captures. The currently tracked screenshot is development-fixture evidence and is not a formal result.
- Local session records, provider logs, credentials, personal paths, and temporary exports.

The current repository contains some internal handoff and development evidence for traceability. Their presence in the working repository is not approval to include them in a future public release. Review the exact release manifest before publication.
