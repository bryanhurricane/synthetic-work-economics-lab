# Implementation and publication plan

> Project planning material. This document is not a substitute for the experimental protocol, researcher decisions, or observed results.

9. Implementation plan
The project is organized into four handoffs. Each handoff is a validation gate, not simply a collection of files to generate.
Handoff 1: Contracts and rules
1.	Define the invoice-input, workflow-output, reference-answer, event-log, dataset-manifest, and financial-exposure schemas.
2.	Define field classifications and case-level applicability.
3.	Define deterministic business rules and acceptance criteria.
4.	Define escalation reason codes, primary-code precedence, and secondary triggered-rule recording.
5.	Define matching tolerances and financial-exposure calculations.
6.	Test schema validity and rule behavior using known examples.
Deliverables: schemas/, business-rule documents, acceptance criteria, escalation reason codes, and field-classification contract.
Exit condition: All schemas validate, the rules are deterministic, and positive and negative tests demonstrate the expected behavior.
Handoff 2: Practice, implementation, and freeze
7.	Build the separate practice dataset and reference answers.
8.	Develop and test the manual and agent-assisted workflows using practice cases.
9.	Build event logging and verify that event sequences support cost reconstruction.
10.	Build scoring and cost-calculation code and test it against known practice outcomes.
11.	Build and test evaluation generation, assignment, sealing, and canonicalization code.
12.	Freeze and commit the complete implementation, model configuration, prompts, rules, schemas, scoring, retry limits, and dependencies.
Deliverables: Practice fixtures, workflow implementations, tested analysis code, generation and sealing code, development notes, and freeze record.
Exit condition: The practice workflow and all supporting components pass validation. The frozen implementation is committed before evaluation data are generated.
Handoff 3: Generate, commit, and execute
13.	Generate the evaluation seed, 24 cases, reference answers, and matching manifest.
14.	Seal the seed, answer key, and category manifest at creation.
15.	Assign and stratify the four six-case blocks.
16.	Publish the canonical SHA-256 commitment before execution.
17.	Execute the four blocks in manual-agent-agent-manual order.
18.	Lock reviewer decisions before releasing the reference answers.
Deliverables: Evaluation dataset, protected artifacts, assignment manifest, public commitment, validated event logs, and locked workflow outputs.
Exit condition: All cases have completed or have a documented protocol-defined failure state, reviewer decisions are locked, and the reference-answer commitment is ready for verification.
Handoff 4: Score, analyze, and publish
19.	Release the seed and reference answers, verify the commitment, score results, calculate costs and exposure, analyze break-even boundaries, and publish reproducibility artifacts.
20.	Write the LinkedIn article using actual findings.
Deliverables: Scored results, cost and exposure summaries, analysis scripts, figures, reproducibility record, and post-execution article.
Exit condition: Results are reproducible from the published artifacts, limitations and deviations are documented, and the article reflects observed evidence rather than anticipated outcomes.
10. LinkedIn article plan
Title: From Generated Output to Accepted Work
Subtitle: A Small Experiment in the Economics of Agentic Workflows
The article is written only after execution and analysis. The repository holds the evidence; the article presents the argument and interpretation.
1.	The finding. Lead with the most consequential actual result. If the agent lowers Accepted-Outcome Cost while producing false accepts, lead with that tension.
2.	The promise of automation. Explain why generating an invoice summary is not the same as producing work ready for downstream use.
3.	Two workflows, one standard. Introduce the 24-case experiment, matched workflows, practice separation, and development freeze. Link the repository for the full methodology.
4.	Generated, accepted, correct. Explain the difference between an output, an approval, and a verified-correct disposition.
5.	What was measured. Cover generation cost, Accepted-Outcome Cost, correctly accepted and dispositioned outcomes, human effort, verification, and exposure.
6.	What happened. Present actual results, raw counts, category-level differences, extraction and disposition performance, and financial exposure.
7.	Where economics change. Explain observed break-even findings and workload sensitivity. Separate observed results from illustrative scenarios.
8.	What this does and does not establish. State the engineering contribution and limitations without claiming universal savings or production-scale performance.
9.	The next engineering problem. Explore how to reduce unnecessary verification without weakening assurance, and what evidence is needed before institutional reliance.
Closing passage
The objective is not to make an AI agent generate an invoice summary as cheaply as possible.
It is to engineer a workflow that consistently produces work worth accepting, at a cost that makes economic sense.
The output is not the product. The accepted work is.
11. Governing principles
•	Development precedes evaluation.
•	Protocol precedes result.
•	Result precedes publication.
•	Acceptance is not proof of correctness.
•	Correct escalation is a successful disposition.
•	Unusual does not automatically mean unacceptable.
•	Missing source information must not be confused with a workflow extraction failure.
•	Extraction, validation, and disposition accuracy are distinct measurements.
•	Economic efficiency does not excuse unacceptable error exposure.
•	Matching criteria, scoring rules, and stopping conditions are frozen before evaluation.
•	Cryptographic integrity is not independent custody.
•	The experiment must be capable of disproving its own premise.
Implementation directive: Begin with Handoff 1. Validate the contracts and deterministic rules before advancing to practice development. Do not generate evaluation cases, tune against evaluation data, or draft findings before the appropriate protocol gates have been satisfied.
