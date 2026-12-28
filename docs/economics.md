# Economic measurement guide

The Calculator and invoice workbench use the same general economic foundation. The primary question is the cost of dependable, correctly dispositioned work. Generated model output is not the economic outcome.

## Resources and measures

- **Time:** provider duration, client latency, human active effort, and review elapsed time are distinct measurements. Event phase durations are not silently summed into an end-to-end duration.
- **Compute:** native token counts and provider timing are retained when available. Illustrative token prices and configured local-compute allocations are explicit alternatives; they are not provider invoices.
- **Human attention:** recorded effort is converted from milliseconds to minutes and valued with the configured hourly rate using the shared `calculate_labor_cost` helper.
- **Risk:** financial exposure describes possible discrepancy or unsafe-approval exposure. It is reported separately from workflow expenditure and is not treated as realized loss.

## Denominators

The application separates cases attempted, model execution attempts, completed business dispositions, and reference-scored outcomes. A recovery request increases model executions for its invoice; it does not add another invoice or disposition.

- **Cost per accepted outcome** uses recorded Accept dispositions where the applicable population is established.
- **Cost per correctly accepted outcome** includes only reference-scored correct acceptances.
- **Cost per correctly dispositioned outcome** includes both correctly accepted and correctly escalated invoices.

Technical failures contribute measured expenditure when cost evidence is complete, but receive no disposition or correctness credit. Unknown or incomplete required cost telemetry withholds a complete total while preserving known subtotals. Zero is reported only when the evidence establishes zero; it is not a substitute for missing data.

Controlled Ollama attempts use only the economic assumptions stored in that run's frozen configuration. The supported inference-cost bases are `unknown`, `local_compute_allocation` (frozen currency and cost per second), and `illustrative_token_pricing` (explicit input/output rates per million tokens keyed to exact provider, model identifier, and digest). Replacement models require their own exact token profile. Profiles and local allocations are assumptions, not provider invoices; missing native telemetry remains unknown. A zero rate is distinct from an absent rate. Alternative pricing bases are not added to the selected basis. The development-only live rehearsal can record these assumptions explicitly and defaults to `unknown`; those inputs do not approve research methodology.

## Calculator modes

The published example is an authored illustration. Hypothetical scenarios expose their assumptions and sensitivity. Recorded-session analysis reconstructs practice evidence and permits separate what-if assumptions without modifying the source session. Exports identify their provenance and remain distinct from raw session files.

![Current rendered published calculator example showing generated outputs, accepted outcomes, and modeled workflow expenditure](images/calculator-published-example.png)

*Published economics example. These authored illustration values are not observed experimental findings.*

The Calculator's two-way sensitivity section varies an outcome rate and additional human review expenditure while holding the scenario's base expenditure and population visible. It uses `total cost = base expenditure + modeled review expenditure` and `outcomes = population × rate`; counts are rounded to the nearest whole outcome with exact halves rounded upward. A zero outcome count has unavailable unit cost. The default standalone example is 100 outputs, $80 fixed non-review expenditure, 60% acceptance, and $40 review expenditure. The Published Example mode can load its compatible values ($70 non-review and $50 review, $120 total) into this analysis.

Sensitivity is available in three contexts. The **Calculator** explores illustrative or hypothetical scenarios. **Practice** shows a collapsed, read-only baseline after a submitted case exists and supports sensitivity analysis only when the reconstructed cost and outcome denominator are sufficient. **Results** presents the same analysis after the selected session's principal observed measurements. Practice and Results use the authoritative session economics reconstruction for recorded costs and outcomes. Their heatmap holds complete recorded total workflow expenditure as the scenario base and varies an explicitly hypothetical additional review-expenditure axis. Recorded labor and inference are not reclassified as review cost, and the heatmap is not a decomposition of those recorded costs. The selected outcome denominator can be approved invoices, correctly approved invoices, or correctly dispositioned outcomes; correct escalations count in the last measure. Rate changes are modeled assumptions, not predictions. Where cost telemetry or outcomes are incomplete, known recorded measures remain visible and the heatmap is withheld rather than filling unknown values with zero.

Generated output counts describe model responses. Approved invoices count human Accept dispositions, whether or not those dispositions are correct. Correctly approved invoices are accepted cases that reference scoring marks correct. Correctly dispositioned invoices include both correctly approved and correctly escalated cases. These labels do not change the calculation definitions above.

Scenario controls are isolated by workspace and session in Practice and Results. Reset returns those controls to the recorded baseline. Continuing a selected session scenario in the Calculator carries its population, expenditure base, rate, and additional-review assumption as editable what-if inputs; it does not alter source evidence or research settings. Switching sessions starts a separate sensitivity state. Deleting a practice session clears its session-scoped controls. No scenario changes persisted records, reopens completed decisions, or changes evaluation configuration. Sensitivity analysis is not independent assurance, a causal estimate, or evidence of realized organizational savings.

## Behavioral and assurance boundaries

Extraction correctness, deterministic validation, disposition correctness, and verification effectiveness remain separate measures. Behavioral findings are attempt-level evidence and do not become invoice outcomes or a composite assurance score. Criteria requiring researcher approval are explicitly marked; this lab does not silently promote proposed materiality rules into an approved experimental method.

Reference scoring is practice feedback, not comprehensive independent assurance. No practice cost or outcome establishes realized savings, staffing effects, or model performance in the controlled population. See the [pre-execution protocol](experiment-protocol.md) for the planned population, matching, execution, and scoring safeguards.
