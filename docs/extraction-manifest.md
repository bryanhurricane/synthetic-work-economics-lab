# Extraction manifest

Source: parent commit `279c9691e06f008b638656ebaeecb07dd2134830`. Extraction used an allowlist; parent Git metadata and excluded documents were not copied.

## Included paths

- `app.py`
- `src/synthetic_work_economics/**` (all package source, including economics, reporting, provider/Ollama, and invoice-processing modules)
- `tests/**` (all tracked automated tests from the source revision)
- `practice/invoice_processing/invoices/**`
- `practice/invoice_processing/reference_answers/**`
- `schemas/**`
- `examples/invoice_processing/scenario.json`
- `pyproject.toml`, `Dockerfile`, `.dockerignore`, `.gitignore`, `.streamlit/config.toml`
- `LICENSE`, `NOTICE`
- `docs/experiment-protocol.md`
- New standalone `README.md`, `CONTRIBUTING.md`, `docs/architecture.md`, `docs/economics.md`, `docs/deployment.md`, `docs/extraction-manifest.md`, `PROVENANCE.md`, and `CITATION.cff`

## Excluded paths and material

- Parent `.git`, remotes, branches, tags, and all historical commit metadata.
- Parent `docs/architecture.md`, the broader capability-expenditure manuscript, internal Handoff and acceptance reports, checklists, and UI-review screenshots. These are either broad/private research context or internal engineering evidence, not required to run the bounded lab.
- Researcher session folders, raw session records, personal exports, local execution logs, caches, temporary screenshots, and evidence ZIP contents.
- Environment files, credentials, private paths, and model weights.
- Any formal evaluation inputs, assignment artifacts, seeds, protected references, or commitments. None were present in the source allowlist.

The authored practice invoices and references remain because they are the visible, reproducible software-validation population. They are not evaluation cases.
