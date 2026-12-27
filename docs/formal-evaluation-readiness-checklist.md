# Formal evaluation readiness checklist

**Status: not ready for formal evaluation.** Handoff 3A-R integrates a complete service-level lifecycle rehearsal using development-only fixtures and mocked providers. It does not authorize or perform formal freeze, generation, commitment publication, or execution.

| Gate | Status | Evidence / remaining work |
| --- | --- | --- |
| 24-case lifecycle integration | Development rehearsal demonstrated | `tests/test_evaluation_runtime.py`; isolated temporary storage; mocked inference only. |
| Generation and allocation | Development fixture validated | 24 cases, 12 pairs, two workflows, four six-case blocks; Handoff 3A-R's four-category composition conflicts with the current protocol's three top-level categories. Resolve before formal freeze. |
| Complete authored references | Development source/reference parity checked | Missing source field, incorrect PO, and regular positive fixture checks; formal references do not exist. |
| Lifecycle coordination and storage | Integrated locally | One atomic lifecycle record per transition; optimistic revision checks; local SHA-256 and permissions do not provide independent custody. |
| Frozen configuration | Collection and execution checks integrated | Source/schema/prompt/model/runtime/settings/retry/economic evidence captured; no dependency lockfile; some runtime-confirmed settings can remain unavailable. |
| Manual and agent workflow execution | Service-level routes demonstrated | Existing workflow classes, reviewer boundary, recovery, attempt evidence and terminal technical failure tested with mocked responses. GUI does not yet expose full case execution and finalization controls. |
| Reference protection and release | Service-level gates demonstrated | Reviewer single-case access, pre-release export boundaries, locking, explicit release, commitment verification, scoring gate, and post-score package exercised. Local administrator can inspect local protected files. |
| Economics and Results parity | Development reconstruction exercised | Existing Results and economics reconstruction produce fixture exports. Live provider/evidence conditions have not been verified. |
| Researcher-facing Evaluation workspace | Preparation and decision recording integrated | Local UI creates preparation records and records evidence-backed decisions; public/demo deployments are blocked. Full lifecycle GUI actions remain unavailable. |
| Browser and live-provider checks | Not verified | AppTest is automated application testing, not browser validation. No live Ollama run was performed in this handoff. |
| Formal approvals | Pending | All 13 decisions in `RESEARCH_DECISIONS` need separate documented researcher decisions; protocol composition discrepancy also needs resolution. |

## Before formal evaluation

- Resolve the protocol versus Handoff 3A-R category-composition discrepancy in the authoritative protocol.
- Complete independent acceptance of the service lifecycle and UI limitations, including a real-browser operational rehearsal.
- Decide whether the dependency snapshot is sufficient or provide a reproducible lock and environment record.
- Establish independent custody, commitment publication, evaluator blinding, and interruption/recovery procedures.
- Record all required methodology approvals with supporting evidence and independently verify actual model/runtime suitability.
- Only after separate authorization, prepare and review a clean formal freeze candidate. Formal generation, seed creation, commitment publication, and controlled execution remain prohibited until then.

This checklist describes readiness gates; it is not approval to begin evaluation.
