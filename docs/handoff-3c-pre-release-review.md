# Handoff 3C pre-release review record

This is an internal maintenance record. It does not authorize a release, change repository visibility, approve methodology, or authorize formal evaluation.

## Overview and reading guide

The Overview now introduces Dokimasia in plain language, identifies the assurance practices used in this laboratory, and says that prior familiarity is unnecessary. The Further reading section retains the five existing articles and adds the household-accountability article. Titles and links were checked against the linked pages; the article's page title is **Picture It: Four Golden Girls, One Checkbook**. The page was rendered in public mode without an Ollama service. An actual headless Chrome capture is retained at `docs/handoff-3a-r2-evidence/overview-dokimasia-reading.png`; it is UI presentation evidence, not research evidence.

## Dependency security

| Component | Finding and action | Status |
| --- | --- | --- |
| setuptools / macOS packaging exclusion | The configured minimum is now 84.1.0 and the exact lock selects 84.2.1. This is above the affected versions reported for the NFC/NFD manifest exclusion issue. The advisory's GitHub page has inconsistent patched-version metadata, so the dependency is pinned above the release identified by upstream fix references rather than relying on that field. | Dependency updated; alert #1 was briefly open in the first post-push API check and cleared after the subsequent push. |
| setuptools / Windows path escape | The configured minimum is now 84.1.0 and the exact lock selects 84.2.1, above the advisory's patched version 84.1.0. | Dependency updated; alert #2 was briefly open in the first post-push API check and cleared after the subsequent push. |
| Pillow / GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) | The locked dependency is Pillow 13.0.0. The advisory currently has no patched release. Code inspection found no Pillow/ImageMath import or image-upload/processing path in the application, package, or tests. Pillow remains installed transitively; this is a reachability assessment, not remediation or an advisory dismissal. | Open residual risk; monitor upstream and scanner results. |

The established `pip-audit` scan against the complete exact requirements lock reported one known vulnerability: `pillow 13.0.0`, CVE-2026-137940. It reported no setuptools vulnerability. The scan used `--no-deps` because the lock is the complete flattened dependency set; pip-audit also noted that the requirements file does not include hashes. GitHub's Dependabot API initially continued to show the two setuptools alerts as open immediately after the first push; after the follow-up push, GitHub reported only the Pillow alert, and both setuptools alerts had cleared. No alert was dismissed. No unrelated dependency was upgraded.

## Documentation and release boundary

The README remains the entry point and links to architecture, economics, deployment, the governing protocol, and the researcher readiness checklist. Detailed operational instructions remain in the checklist; the experimental protocol was not rewritten. The checklist status now describes a pre-release software candidate and does not imply researcher approval. Internal handoff reports and screenshots remain in place for traceability and are marked for exclusion from a future public package by default. Retain a verified archive before moving or removing any sole copy.

The repository has Apache 2.0 `LICENSE`, attribution in `NOTICE`, citation metadata in `CITATION.cff`, and extraction/session-isolation details in `PROVENANCE.md`. Public and demonstration mode safeguards remain covered by the existing application tests and source review. The standalone default workbench remains isolated at `~/.synthetic-work-economics-lab/workbench`. No formal population, seed, assignment, protected answer key, commitment, local session, or release artifact was created in this review. Docker packaging uses explicit source copies and excludes local development material; Docker runtime was not exercised here. Any future source distribution or wheel still needs explicit manifest inspection before release.

## Validation evidence

- Clean Python 3.13 environment: exact dependency lock installation and editable source installation completed.
- Exact-lock verification: 39 pinned packages, setuptools 84.2.1, zero version mismatches.
- `pip check`: no broken requirements.
- `pip-audit`: one Pillow advisory described above; no setuptools finding.
- Full suite in the clean environment: 294 passed, 12 subtests.
- Compilation and imports: `app`, invoice-processing package, and tests compile; application and invoice package import successfully.
- Streamlit AppTest: Overview/public-mode application test passed and checks the Dokimasia introduction and new article link.
- Browser: loopback public-mode Streamlit rendered the Overview in headless Chrome; page content and the full-page screenshot were inspected. This is a browser smoke check, not a formal workflow rehearsal.
- Live Ollama inference and Docker runtime were not tested as part of this pass.

## Readiness determination

Editorial and targeted dependency maintenance is complete for review. This is not a public-release approval or experimental freeze. The unresolved Pillow advisory, lack of artifact-manifest verification for a built wheel/source distribution, pending independent acceptance, outstanding researcher decisions, and unverified live-provider/Docker operation remain release or research readiness limitations.
