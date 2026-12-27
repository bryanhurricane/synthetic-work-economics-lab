# Proposed public documentation inventory

This is a pre-publication planning record. It does not publish a release, create a DOI, or declare the experiment frozen. Any later public package should be assembled from an explicitly reviewed source revision.

## Reproducibility and operating materials

- `README.md`: project entry point, quick start, practice boundaries, and links to the authoritative method and guides.
- `LICENSE`, `NOTICE`, and `CITATION.cff`: licensing, attribution, and citation metadata.
- `docs/experiment-protocol.md`: governing pre-execution methodology.
- `docs/architecture.md`, `docs/economics.md`, and `docs/deployment.md`: architecture, measurements, and setup detail; the README links here rather than duplicating full sections.
- `docs/formal-evaluation-readiness-checklist.md`: researcher preparation and lifecycle procedures, after current status is reviewed.
- `schemas/`, `practice/invoice_processing/`, and `src/`: contracts, authored practice materials, and implementation.
- `tests/`, `pyproject.toml`, `requirements-lock.txt`, Docker files, and CI workflow: reproducibility and software assurance evidence.
- Post-execution raw and derived research artifacts, only after separate authorization, scoring, commitment verification, privacy review, and an explicit publication decision.

## Internal development material to exclude from a public reproducibility package by default

- `docs/handoff-*.md` and other internal implementation task records.
- Independent sandbox acceptance reports, proposed patches, and review correspondence.
- `docs/handoff-3a-r2-evidence/` screenshots and temporary browser captures. The reviewer screenshot shows a development fixture; the Overview screenshot documents UI presentation. Neither is experimental evidence.
- `docs/implementation-and-publication-plan.md` and this inventory: internal planning and release-boundary records.
- `docs/handoff-3c-pre-release-review.md`: internal security and validation record; not a public readiness claim.
- Local session records, provider logs, credentials, personal paths, and temporary exports.

The handoff records and screenshot can be archived outside the public-facing package after a verified archival copy is retained; do not delete their only surviving copies. The current repository remains private and no public release artifact is authorized. Before any later release, inspect both the repository tree and the built wheel/source distribution against an explicit manifest. Practice reference answers are authored software fixtures; keep them clearly separated from any future protected evaluation references.
