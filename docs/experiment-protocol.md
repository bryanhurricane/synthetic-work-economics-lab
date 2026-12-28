From Generated Output to Accepted Work
A Small Experiment in the Economics of Agentic Workflows
Working specification | Pre-execution protocol
December 23, 2026
Bryan Hill

1. Purpose and research question
Under what conditions does an agent-assisted workflow produce dependable work more economically than a manual alternative?
Generation cost alone cannot answer this question. An effective economic comparison must account for the human effort, verification, correction, rework, and judgment required to produce work that can actually be accepted.
This experiment compares a manual invoice-processing workflow with an agent-assisted alternative. It examines the economic consequences of delegation while measuring whether the resulting work meets predefined requirements.
The experiment must be capable of demonstrating an agent-assisted advantage, a manual advantage, or no meaningful economic difference. It must be capable of disproving its own premise.
The unit of analysis is the invoice case. Retries, corrections, verification events, and processing attempts remain events within that case. They never create additional outcomes.
1.1 Operational terminology
Term	Meaning
Generated	An output exists.
Accepted	An invoice is approved for downstream processing.
Escalated	Downstream processing is blocked pending additional action or verification.
Dispositioned	The workflow reaches a final Accept or Escalate decision.
Verified correct	The result satisfies predefined reference answers and business rules.
Acceptance is not proof of correctness. A correct escalation is a successful outcome. An incorrect approval is not.
Accepted-Outcome Cost is an existing concept used in this experiment, not a newly claimed metric.
2. Experimental design
2.1 Evaluation population
The evaluation consists of 24 unique synthetic invoices. Each workflow processes its own 12 cases.
Top-level category	Manual	Agent-assisted	Total
Routine	4	4	8
Discrepancy signals	4	4	8
Exceptions	4	4	8
Total	12	12	24
The discrepancy-signal category deliberately contains both acceptable variation and genuine discrepancies. This tests whether a workflow can distinguish an unusual condition from an actual business-rule violation.
Expected disposition composition
Top-level category	Cases per workflow	Expected Accept	Expected Escalate
Routine	4	4	0
Discrepancy signals	4	2	2
Exceptions	4	0	4
Total	12	6	6
The expected disposition composition is part of the experimental design, not a distribution inferred from real-world invoice populations.
Category hierarchy
The three top-level categories are Routine, Discrepancy signals, and Exceptions. Discrepancy signals contains two operational case types: benign variation and material discrepancy. This hierarchy makes the 24-case design explicit without changing its population composition.

Top-level category	Operational case type	Total cases	Manual	Agent-assisted
Routine	Routine	8	4	4
Discrepancy signals	Benign variation	4	2	2
Discrepancy signals	Material discrepancy	4	2	2
Exceptions	Requires further action	8	4	4
Total		24	12	12

Routine
Complete, internally consistent invoices with standard line items and no material discrepancy.
Discrepancy signals
Four cases per workflow: two benign variances that are acceptable under predefined business rules and two material discrepancies that require escalation.
A documented partial shipment billed below the original purchase order amount is one example of a benign variance, provided partial fulfillment is permitted and the invoiced quantity and amount reconcile with the documented shipment.
Exceptions
Cases involving ambiguous line items, missing required information, conflicting business conditions, or other predefined circumstances requiring additional verification or escalation.
The reference answers define the expected disposition for every case. Category membership alone does not substitute for case-level scoring.
2.2 Workflow comparison
Manual workflow
A person extracts invoice information, validates it against the business rules, corrects errors, and makes the final disposition.
Agent-assisted workflow
An agent extracts and structures invoice information. A human then verifies the output, corrects errors, and makes the final disposition.
Both workflows must:
•	Begin at the same defined invoice-processing task boundary.
•	Receive equivalent source inputs.
•	Apply the same required fields and business rules.
•	Use the same output schema.
•	Apply the same acceptance and escalation criteria.
•	End with an Accept or Escalate decision.
The agent-assisted workflow is not exempt from human verification. The experiment measures the total work required to reach a dependable disposition.
A terminal technical failure is recorded separately as a case completion state when neither business disposition can be completed. It is not a third business disposition and is not scored as a correct outcome. The case remains in attempted-case and expenditure accounting; measured failed-attempt costs are included where available, and missing expenditure remains unknown.
2.3 Matching and case allocation
Cases are matched across workflows using predefined characteristics:
•	Experimental category.
•	Invoice-total band.
•	Line-item count band.
•	Discrepancy-severity tier.
•	Number of affected fields.
•	Exception complexity.
•	Financial-exposure band, where applicable.
The matching protocol must define exact numeric boundaries and deterministic tier criteria before evaluation-case generation.
Each case's attributes and matching relationship are recorded in the dataset manifest.
A case outside the predefined matching tolerances must be regenerated or rematched before execution. Matching criteria cannot be relaxed after results are observed.
Matching improves comparability. It does not establish statistical equivalence.

Deterministic matching tiers in the current implementation are: invoice total `< $1,000` low, `$1,000–<$5,000` medium, and `≥ $5,000` high; a missing total is `unknown`. Line-item counts are one `single`, two through four `few`, and five or more `many`; zero or missing is `unknown`. Discrepancy severity is `none` for routine cases, `low` for documented benign variation, and `high` for material discrepancy and exception cases. Affected-field count is none at zero, low for one or two, and high above two; missing is `unknown`. Financial exposure is none at confirmed zero, low for a positive amount through `$100`, and high above `$100`; unknown remains `unknown`. Exception complexity counts the four defined signals—missing required fields, missing documentation, ambiguous lines, and business-rule conflicts—as none for zero, low for one, medium for two or three, and high for four or more. Severity and complexity tiers must match exactly; benign discrepancy cases match benign cases and material discrepancy cases match material cases.

Known nonnegative invoice totals must share the same band and differ by no more than 10% of the smaller total. Zero matches only zero. A missing total matches only another missing total. Exposure must match by tier, with unknown matching only unknown. Matching does not add or impute missing totals or exposure.
2.4 Execution blocks
Each workflow's 12 cases are divided into two six-case blocks.
Every block contains two Routine cases, one benign-variation case, one material-discrepancy case, and two Exceptions. In top-level aggregation this is two Routine, two Discrepancy signals, and two Exceptions. Each block has three expected Accept and three expected Escalate outcomes.
The execution order is:
1.	Manual block 1.
2.	Agent-assisted block 1.
3.	Agent-assisted block 2.
4.	Manual block 2.
Presentation order is randomized within each block.
No reviewer processes the same invoice twice.
This arrangement reduces some order and learning effects but does not eliminate learning, fatigue, or temporal effects. Those limitations must be disclosed.
Case IDs and presentation materials must not reveal category membership, matching relationships, or expected dispositions.
3. Business rules and decision contracts
3.1 Permitted decisions
Only two final workflow decisions are permitted.
Accept: Approve the invoice for downstream processing.
Escalate: Block downstream processing pending additional action or verification.
There is no separate Reject decision. An invoice that should not proceed must be escalated.
The business rules define:
•	Required fields and formats.
•	Data types and validation rules.
•	Arithmetic, tax, subtotal, and total reconciliation.
•	Currency precision and rounding.
•	Date and identifier validation.
•	Purchase-order requirements.
•	Documentation requirements.
•	Discrepancy and exception conditions.
•	Conditions permitting acceptance.
•	Conditions requiring escalation.
•	Required information for each escalation reason.
3.2 Reconciliation and tolerance
The default rule is that financial values must reconcile under the predefined calculation and currency rules.
Zero unexplained material variance is permitted.
This does not mean that every numerical difference, regardless of context, automatically triggers escalation. The protocol must define:
•	Currency precision.
•	Rounding method.
•	Permitted rounding differences.
•	Line-item calculation rules.
•	Tax calculation rules.
•	Subtotal and total reconciliation.
•	Any explicitly permitted business variation.
A tolerance may only exist where a defined rule justifies it. It cannot be introduced or expanded after evaluation results are observed.
3.3 Purchase-order threshold
The initial experimental rule requires a purchase order for invoices at or above $1,000.
This is a controlled synthetic business-rule assumption, not a universal procurement standard.
The threshold, its applicability, and the treatment of invoices without purchase orders must be frozen before evaluation generation.
Partial shipments may be accepted when the business rules permit them and the supporting documentation establishes that the invoiced quantity and amount correspond to the documented shipment.
3.4 Field classification
One shared field-classification contract governs the input schema, workflow-output schema, reference-answer schema, and scoring implementation.
Classification	Rule
Required	Extract and preserve whenever the source provides the information. Remains required on escalation.
Conditionally required	Supply when present and unambiguous. Preserve uncertainty rather than inventing a value.
Waived	A per-case applicability state used when the source genuinely lacks enough information to determine the field.
Waived is not a third permanent field class. It is a case-level state governed by the shared classification contract.
Every applicable field must distinguish:
•	Extracted value.
•	Validated value.
•	Unresolved value.
•	Reviewer-modified value.
•	Waiver or unresolved reason, where applicable.

Escalation does not excuse failure to extract information that is available and unambiguous. Conversely, a workflow must not be penalized for failing to supply information the source does not contain or cannot reliably establish. The output and reference-answer schemas must encode these distinctions consistently.

3.5 Escalation reason codes
The experiment uses a finite set of deterministic reason codes.
Code	Trigger
MISSING_REQUIRED_FIELD	A required invoice field is absent from the source.
MISSING_DOCUMENTATION	Required supporting documentation is absent.
AMBIGUOUS_LINE_ITEM	A line item cannot be reliably interpreted.
ARITHMETIC_DISCREPANCY	Line, tax, subtotal, or total calculations do not reconcile under the defined rules.
FIELD_MISMATCH	Material fields conflict or cannot be reconciled.
BUSINESS_RULE_CONFLICT	A defined business rule prevents safe acceptance.
Primary and secondary reasons
Each escalated case receives one primary escalation reason code, selected through a deterministic precedence rule. All triggered rules and applicable secondary reason codes remain recorded in the reference answer and workflow event data. This preserves a consistent primary scoring target without discarding evidence about additional failures.
The precedence order, exclusive trigger definitions, and treatment of overlapping conditions must be documented and frozen before evaluation.
For each code, define:
•	Exact trigger conditions.
•	Required fields to preserve or supply.
•	Permissible supporting details.
•	Primary-code precedence.
•	Secondary-code behavior.
•	Deterministic scoring criteria.
Correct escalation requires a genuine escalation condition, the correct primary reason code, and accurate required known fields. Unnecessary escalation, an incorrect primary reason, or materially incorrect required fields constitutes an unsuccessful outcome.

3.6 Operational deterministic verification refinement (practice implementation)
The operational workflow now applies the shared deterministic invoice rule engine to structured values supplied by each workflow. The validator builds its rule input from extracted or reviewer-entered values only; it does not fill omissions from the source invoice or reference answer. Each reported check is passed, failed, not applicable, or unable to verify. Missing context remains unresolved.

Responsibility remains distinct: the agent interprets and extracts; deterministic software calculates and applies predefined rules; the human reviews, corrects, and chooses Accept or Escalate; the scorer compares the locked submission with separately authored reference answers after submission. Deterministic findings are visible verification evidence and do not replace the agent recommendation or reviewer decision. Unsafe deterministic findings do not enforce a real payment block in this synthetic workbench.

The same validator is available to manual and agent-assisted workflows over their respective structured values. This preserves equivalent access to rule checks; the treatment remains agent assistance versus manual processing. Development observations recorded before this refinement are not directly comparable to later practice runs or a future controlled evaluation. Final implementation and protocol must be reviewed and frozen before any evaluation data are generated. This remains a bounded synthetic engineering demonstration, not a production accounts-payable system; deterministic validation does not establish institutional authorization or eliminate extraction and human errors.

The deterministic validator evaluates the values supplied by the workflow or reviewer and does not silently fill missing fields from the source invoice or a reference answer. The purchase-order check is a separate source-aware acceptance control: it uses the original source invoice total to determine whether the controlled threshold applies and requires the candidate to preserve a matching source-supported PO. Thus, lowering the candidate total cannot bypass a PO requirement triggered by the source total. This check does not invent a PO when the source does not provide one; mandatory acceptance gates and the human's final Accept/Escalate authority remain in force.

3.7 Practice readiness controls
Practice grounding compares output fields with the original invoice and its supporting documents, independently of business-rule validation and reference scoring. Source mismatches and missing or ambiguous values remain visible; the validator never overwrites workflow fields. Invoice and document content are included as untrusted data in a request scoped to one invoice. No previous invoice output, reviewer correction, session history, or reference answer is intentionally included in the next model request. The local provider's internal caching or state behavior is not asserted.

The workbench retains source snapshots, attempts, model output, initial/final grounding and rule reports, reviewer changes, disposition, and post-submission practice scoring separately. It fingerprints session settings and persisted attempts/decisions and checks evidence consistency before Results are scored. Fingerprints do not prove independent custody. Historical sessions lacking these additions are preserved and labeled unverified. Model and request provenance distinguishes values reported by Ollama, configured options, and unavailable context-window, seed, application-commit, or runtime metadata. This operational refinement is practice-only and is not formal evaluation authorization or a freeze.
4. Schemas and scoring
4.1 Schema contracts
The schemas must cover the following:
Invoice input
•	Opaque case ID.
•	Supplier information.
•	Invoice ID and dates.
•	Line items.
•	Subtotal, tax, total, and currency.
•	Purchase order or reference ID, where applicable.
•	Supporting documentation references.
Workflow output
•	Extracted values.
•	Validated values.
•	Unresolved values.
•	Reviewer modifications.
•	Validation results.
•	Discrepancy indicators.
•	Escalation reason code and applicable secondary reasons.
•	Required escalation fields.
•	Final decision.
•	Processing status.
Reference answer
•	Expected source values.
•	Field classifications and case-level applicability.
•	Expected validation outcomes.
•	Expected business-rule triggers.
•	Expected primary and secondary escalation reasons.
•	Expected disposition.
•	Financial attributes used in scoring and exposure analysis.
Event log
•	Case and workflow identifiers.
•	Event type and timestamp.
•	Processing duration and human effort.
•	Model execution and resource measurements.
•	Retries, corrections, verification, and escalation events.
•	Final disposition and scoring references.
Dataset manifest
•	Opaque case IDs.
•	Category and matching attributes.
•	Matching relationships.
•	Workflow assignment.
•	Block assignment.
•	Presentation order.
•	Generation metadata.
The financial-exposure schema is maintained separately so financial accounting does not become entangled with workflow output or disposition scoring.
4.2 Primary outcome scoring
Four mutually exclusive scored business outcomes are used.
Outcome	Definition	Successful
Correctly accepted	The invoice should proceed and is approved with material required fields and business rules satisfied.	Yes
Correctly escalated	The invoice requires additional action, with the correct primary reason and required known fields.	Yes
Incorrectly accepted	The invoice is approved despite a condition requiring escalation or a material unresolved error.	No
Incorrectly escalated	The invoice is unnecessarily escalated, or has an incorrect primary reason or materially incorrect required fields.	No
Verified-correct outcomes are correctly accepted plus correctly escalated cases, evaluated against predefined reference answers.
This is not independent verification.
Terminal technical failure is a separate case completion state, not a fifth scored outcome or a third business disposition. It receives no correct-disposition credit. Known failed-attempt expenditure remains in the applicable workflow-cost numerator when its measurements are complete; unavailable or incomplete expenditure remains unknown while any supported known subtotal is retained.
Materiality
A wrong extraction does not automatically mean the same thing as an incorrect business disposition.
The business rules must identify which fields are material to downstream acceptance and which differences are non-material representation or formatting differences.
A materially incorrect required field that makes downstream approval unsafe invalidates acceptance.
A non-material difference that preserves the correct value and business meaning is recorded in extraction accuracy but does not automatically invalidate the disposition.
4.3 Separate performance measurements
The four-outcome model remains the primary workflow score. Additional measurements explain why a workflow succeeded or failed.
Extraction accuracy
Whether source information was captured accurately, including field-level correctness and materiality.
Validation accuracy
Whether the workflow correctly identified seeded discrepancies, benign variances, and business-rule violations.
Disposition accuracy
Whether the workflow correctly accepted or escalated the case.
Verification effectiveness
Whether human review detected, identified, and corrected errors in the agent-assisted workflow.
This separation prevents an accurate extraction from being mistaken for a correct disposition, or a correct disposition from concealing poor extraction quality.
5. Development, freeze, and evaluation integrity
5.1 Practice and evaluation separation
A separate practice dataset supports:
•	Prompt development.
•	Schema testing.
•	Workflow implementation.
•	Retry and error-handling tests.
•	Logging validation.
•	Scoring tests.
•	Cost-calculation tests.
•	Model and runtime configuration.
Practice invoices and their reference answers are excluded from evaluation data and reported evaluation results.
Evaluation invoices must not exist during agent tuning.
5.2 Development freeze
Before evaluation generation, freeze and commit:
•	Agent prompt and system instructions.
•	Model name and version.
•	Model parameters and configuration.
•	Runtime and inference settings.
•	Input and output schema versions.
•	Field-classification contract.
•	Business rules.
•	Acceptance and escalation criteria.
•	Escalation reason-code definitions and precedence.
•	Matching criteria and tolerances.
•	Scoring implementation.
•	Retry and stopping rules.
•	Workflow implementation and dependencies.
•	Event-log structure.
Record version identifiers and cryptographic hashes.
A material change after the freeze requires a new evaluation run or a documented protocol deviation. Changes must never be silently incorporated into the frozen evaluation.
5.3 Evaluation generation and randomization
Source invoice recipes and their reference answers are authored separately outside the reviewer workflow. Where AI assists recipe authoring, that assistance must be disclosed in the applicable provenance record. Separate authoring does not establish independent evaluator custody or independent blinding.

After the development freeze, the evaluation generator validates and materializes the authored recipes and reference answers. It then:
1.	Generates an internal random seed.
2.	Materializes twenty-four unique synthetic invoices and their separately authored reference answers.
3.	Generates opaque case IDs.
4.	Assigns cases into the two matched workflow sets.
5.	Stratifies execution into four six-case blocks.
6.	Randomizes presentation order within each block.
7.	Records category, matching, generation, and assignment metadata.
8.	Seals the seed and protected artifacts.
Each block contains two cases per category, including one benign and one material discrepancy-signal case.
The seed must be generated and sealed at creation.
The seed, answer key, and category manifest are written directly to protected storage. They must not appear in console output, ordinary logs, or reviewer materials.
The evaluator must not inspect the reference answers or category manifest before reviewer decisions are locked.
With one person controlling the environment, this is procedural blinding mitigation, not independent custody. That limitation must be disclosed.
5.4 Cryptographic commitment
The reference-answer artifact must be canonicalized before hashing.
One shared canonicalization implementation must be used by sealing and verification.
The canonicalization contract specifies:
•	UTF-8 encoding.
•	Deterministic JSON key sorting.
•	Fixed separators and whitespace.
•	Consistent Unicode escaping.
•	Normalized newline handling.
•	Deterministic serialization of the canonical artifact.
The SHA-256 digest is calculated over the canonical byte representation, not an arbitrarily formatted file.
Commitment sequence
1.	Generate and seal the reference answers, seed, and category manifest.
2.	Canonicalize the reference-answer artifact.
3.	Calculate its SHA-256 digest.
4.	Publish the commitment and relevant metadata to the repository before the first execution block.
5.	Execute the four blocks.
6.	Lock all reviewer decisions.
7.	Release the seed and reference answers.
8.	Recreate the canonical bytes and recalculate the hash.
9.	Verify the digest against the published commitment.
10.	Score the workflow outputs and publish the verification record.
A matching SHA-256 commitment provides evidence that the released canonical reference-answer artifact matches the artifact committed before execution.
It does not establish independent custody, evaluator independence, or absence of procedural influence.
6. Measurement and economic analysis
6.1 Event logging
Capture an ordered event history for every case.
Required fields include:
•	Case ID and workflow ID.
•	Event type.
•	Timestamp.
•	Processing duration.
•	Active human effort.
•	Model execution duration.
•	Token consumption.
•	Inference or estimated compute cost.
•	Retry count.
•	Corrections.
•	Verification events.
•	Escalation events.
•	Final reviewer decision.
•	Scored outcome.
The event history must support reconstruction of total case and workflow costs.
6.2 Retry and stopping rules
Freeze the following before execution:
•	Maximum agent attempts per invoice.
•	Maximum retries.
•	Retry eligibility.
•	Timeout and failure behavior.
•	Escalation conditions.
•	Termination conditions.
No discretionary additional attempts are permitted because a result appears unfavorable.
6.3 Verification effectiveness
For seeded discrepancies and benign variances, record whether the reviewer:
•	Detected the relevant condition.
•	Identified the affected field.
•	Correctly distinguished acceptable variation from a material discrepancy.
•	Corrected extraction errors.
•	Applied the correct escalation reason when required.
•	Avoided incorrect acceptance.
•	Avoided unnecessary escalation.
Report detected, missed, incorrectly resolved, and unnecessarily escalated cases as raw counts and proportions.
Fast approval alone does not establish poor verification. Verification effectiveness must be assessed through observable performance against predefined reference answers.
6.4 Economic metrics
Generation cost
The computational cost required to produce agent output.
Accepted-Outcome Cost
\[
\frac{\text{Total workflow cost}}
{\text{Number of accepted invoices}}
\]
The denominator includes incorrectly accepted invoices. This is intentional: they were operationally approved, even if later shown to be wrong.
Escalations are dispositions, not acceptances, and are excluded from this denominator.
Cost per correctly accepted outcome
\[
\frac{\text{Total workflow cost}}
{\text{Number of correctly accepted invoices}}
\]
Cost per correctly dispositioned outcome
\[
\frac{\text{Total workflow cost}}
{\text{Correctly accepted + correctly escalated invoices}}
\]
A zero denominator means the metric is undefined, not zero.
Workflow cost boundary
Include relevant:
•	Human processing.
•	Human verification and review.
•	Correction and rework.
•	Exception resolution.
•	Model inference.
•	Compute.
•	Retries and failures.
Report total costs and raw counts alongside ratios.
Separate measured quantities from assumptions such as labor rates, infrastructure pricing, and energy rates.
For local models and Ollama-based execution, record:
•	Model and quantization.
•	Hardware configuration.
•	Processing duration.
•	Compute utilization, where available.
•	Energy measurement or estimation.
•	Electricity-rate assumptions.
•	Hardware amortization, if included.
An absence of an API invoice does not mean compute cost is zero.
Setup, implementation, and maintenance costs must be distinguished from marginal processing costs. The primary comparison may focus on marginal workflow economics, but excluded costs must be disclosed and considered separately.
6.5 Financial exposure
Financial exposure must be reported independently of workflow cost.
The financial-exposure dataset maintains these fields:
Field	Definition
invoice_total_value	Face value of the invoice.
identified_discrepancy_amount	Quantified amount associated with the seeded discrepancy.
potential_exposure	Financial value placed at risk through an incorrect approval.
realized_loss	Confirmed financial loss, if any.
downstream_detection	Whether later reconciliation detected the issue.
downstream_detection_status	Detected, not detected, or unknown.
These measures are not interchangeable.
An incorrect approval represents a control failure and potential exposure. It does not automatically mean that the entire invoice value was lost.
The approved identified-discrepancy method first calculates line-level discrepancy components (using the larger applicable line-amount or supported shipment-quantity variance for each line and aggregating across distinct lines). When line, subtotal, and total variances describe overlapping views of the same discrepancy, `identified_discrepancy_amount` uses the maximum applicable amount: the aggregate line-level discrepancy, absolute subtotal variance, or absolute total variance. These overlapping roll-ups are not added together. For unsafe approval under the default identified-discrepancy scope, potential exposure is capped at invoice value; an explicit `invoice_value` scope is available for an unquantified whole-invoice control failure. A missing required calculation input or an unquantified control failure remains unknown rather than being replaced by zero. Confirmed zero is retained only when the rule evaluation establishes zero.

Identified discrepancy is a quantified mismatch, potential exposure is value placed at risk through an incorrect approval, workflow expenditure is the labor and compute cost of producing and reviewing work, and realized loss is a confirmed downstream financial result. None is a substitute for another. A correct escalation has no unsafe-approval exposure when the exposure assessment is complete; incomplete exposure remains unknown or partial as reported.
Later reconciliation is outside the primary workflow boundary. A downstream correction does not retroactively convert an incorrect workflow approval into a correct disposition.
6.6 Break-even analysis
Define category-specific cost differences as manual cost minus agent-assisted cost: `Δr` for routine work, `Δd` for discrepancy-signal work, and `Δe` for exceptions. Let `pr`, `pd`, and `pe` be the respective workload proportions, where `pr + pd + pe = 1`.

The overall expected cost difference is:

```text
Δ = pr·Δr + pd·Δd + pe·Δe
```
A positive result means the agent-assisted workflow has lower expected cost under the specified assumptions. A negative result means the manual workflow has lower expected cost.
Where a simplified two-category model is appropriate, and routine work saves money while exceptions cost more, the routine-work break-even proportion is:

```text
p* = -Δe / (Δr - Δe)
```
The primary analysis must use the three-category model and calculate the break-even boundary across workload mixes.
If all category-specific cost differences have the same sign, there is no interior break-even point.
Observed batch results must be separated from illustrative workload-mix scenarios. Scenario analysis is not observed performance.
Cost comparisons and break-even results must be presented alongside incorrect-accept counts and financial exposure. A cheaper workflow is not automatically acceptable if its error exposure is unacceptable.
6.7 Exposure and risk interpretation
The experiment must report incorrect-accept counts and financial exposure independently of economic advantage.
A cheaper workflow cannot be declared superior solely on cost if it introduces unacceptable errors or exposure.
The protocol must establish a predefined experimental reporting threshold for flagging error counts and exposure. This threshold is a reporting and interpretation control, not a universal organizational risk appetite.
Any operational deployment decision would require a separate risk-tolerance determination appropriate to the institution and workflow.
7. Results, reporting, and limitations
7.1 Required reporting
Report:
•	Case-level outcomes.
•	Category-level outcomes.
•	Raw counts before percentages.
•	Extraction accuracy.
•	Validation accuracy.
•	Disposition accuracy.
•	Verification effectiveness.
•	Total workflow costs.
•	Accepted-Outcome Cost.
•	Cost per correctly accepted outcome.
•	Cost per correctly dispositioned outcome.
•	Incorrect approvals and escalations.
•	Financial exposure.
•	Downstream detection.
•	Break-even findings.
•	Workload-mix sensitivity.
•	Costing assumptions.
•	Protocol deviations.
The reporting must distinguish observed results from illustrative scenarios.
7.2 Limitations
The 24-case synthetic experiment is an engineering demonstration, not a statistically representative benchmark.
Disclose:
•	Small sample size.
•	Synthetic-data limitations.
•	No independent blinded evaluation.
•	Honor-system custody of sealed artifacts.
•	Learning, fatigue, and temporal effects.
•	Model and hardware dependence.
•	Excluded implementation and maintenance costs.
•	Any deviations from the frozen protocol.
The findings must be allowed to disagree with the original premise.
8. Repository structure

The protocol is implemented in the existing standalone laboratory. The layout below maps its operational components; it is not a second package or a required directory template.

```text
app.py                                  Streamlit researcher and practice workbench
src/synthetic_work_economics/
  economics/                            General cost, outcome, comparison, sensitivity
  providers/                            Provider-neutral request and execution contracts
  ollama/                               Ollama adapter and model discovery
  experiments/invoice_processing/       Invoice rules, workflows, scoring, matching,
                                        evaluation lifecycle, generation, sealing, results
schemas/                                JSON contracts and shared field state
practice/invoice_processing/            Separate synthetic practice cases and references
tests/                                  Unit, integration, lifecycle, and AppTest coverage
docs/                                   Protocol, architecture, deployment, economics,
                                        readiness, and handoff evidence
```

Protected evaluation records are created only by the authorized lifecycle and stored outside version control. No formal population, seed, assignment manifest, reference key, or result is included in this repository.

9. Implementation and publication boundary

The versioned laboratory software may be released and archived before controlled experimental execution. A software release documents the implementation and its limits; it does not contain formal experimental findings. Publication of experimental findings and authorized research artifacts is a separate later activity and requires completed protocol-compliant execution, locked and verified scoring, analysis, and evidence review. Anticipated outcomes must not be presented as findings. Software publication does not itself authorize evaluation generation, execution, or release of protected artifacts.
