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

## Behavioral and assurance boundaries

Extraction correctness, deterministic validation, disposition correctness, and verification effectiveness remain separate measures. Behavioral findings are attempt-level evidence and do not become invoice outcomes or a composite assurance score. Criteria requiring researcher approval are explicitly marked; this lab does not silently promote proposed materiality rules into an approved experimental method.

Reference scoring is practice feedback, not comprehensive independent assurance. No practice cost or outcome establishes realized savings, staffing effects, or model performance in the controlled population. See the [pre-execution protocol](experiment-protocol.md) for the planned population, matching, execution, and scoring safeguards.
