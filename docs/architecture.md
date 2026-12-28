# Laboratory architecture

The repository is a standalone distribution of the invoice-processing workbench and the economic components it uses. It retains the parent package structure so the application, practice workflows, and general economic tools share one implementation.

## Layers

- `app.py` routes Overview, Calculator, Demonstration, Practice, Model Manager, Results, and the locked Evaluation workspace.
- `src/synthetic_work_economics/economics/` supplies Decimal-based costs, outcome denominators, workflow comparison, sensitivity analysis, and Calculator rendering.
- `src/synthetic_work_economics/providers/` defines provider-neutral execution contracts. `ollama/` implements local readiness, inventory, operation coordination, and execution integration.
- `experiments/invoice_processing/` holds invoice-specific contracts, deterministic rules, source grounding, verification, scoring, behavioral assessment, event measurement, result reconstruction, persistence, and practice workflows.
- `practice/invoice_processing/` contains only authored synthetic practice inputs and their post-submission reference answers.
- `schemas/` documents versioned invoice, output, reference, event, manifest, field-state, and exposure contracts.

## Request and decision boundary

The manual and agent-assisted paths receive the same invoice and applicable supporting documents. The agent proposes extracted values and a recommendation. Structural checks validate the response contract, source grounding compares candidate values with available material, and deterministic code checks business rules. The reviewer corrects and validates fields, then explicitly chooses Accept or Escalate. Reference scoring occurs after submission.

The model does not see the practice reference answer and cannot submit a final disposition. A correct escalation is a successful disposition when the source or rules do not support dependable acceptance. Technical failure is preserved separately from business outcomes.

```mermaid
flowchart LR
    S[Same synthetic source invoice] --> M[Manual extraction]
    S --> A[Agent extraction and provisional recommendation]
    M --> G[Source grounding]
    A --> G
    G --> V[Deterministic verification]
    V --> H[Human review and explicit Accept or Escalate]
    H --> L[Lock submitted decision and evidence]
    L --> P[Post-submission reference scoring]
```

Both workflows receive the same source evidence and pass through the same grounding and deterministic verification controls. The reviewer retains final decision authority; reference scoring occurs only after submission.

![Current rendered deterministic verification table and blocked Accept control for a synthetic invoice missing its required purchase order](images/deterministic-verification-blocked-approval.png)

*Illustrative practice demonstration: the synthetic invoice exceeds the controlled purchase-order threshold, and the application blocks an unsafe Accept while the mandatory check remains unresolved.*

![Current rendered practice after-action review showing two synthetic candidate behavioral findings retained as remediated after correction](images/remediated-behavioral-finding.png)

*Development illustration from an isolated, hand-authored synthetic practice fixture; no provider executed this output. The candidate findings are shown as remediated after source-supported correction. This is not a model observation or controlled finding.*

## Evidence and cost reconstruction

Execution records, event logs, reviewer intervals, and locked decisions are stored in local session files outside tracked source by default. Results and the recorded-session Calculator derive their counts and economics from shared reconstruction code. A case remains the outcome unit even when it contains multiple model executions. Unknown measurements remain unknown; scenario assumptions and evidence-derived costs are labeled separately.

## Evaluation boundary

The Evaluation workspace exposes coordinator-gated researcher preparation and controlled lifecycle operations. Its existence does not authorize a freeze or research execution. The protocol describes the planned controlled design; it is not an evaluation dataset. This repository contains no formal evaluation inputs, seed, assignment manifest, protected answer key, or public commitment.
