# Provider extension proposal

**Status:** Proposal. Hosted providers are not implemented and are outside the current controlled experiment.
**Written against:** commit `16a9732`

## Goal

Evaluate hosted models (for example, OpenAI, Anthropic, Google, or models served through Amazon Bedrock) alongside local Ollama models without changing the invoice rules, scoring, or economic definitions.

The research question this would open: when does a higher per-token price pay for itself through less review and correction? A more expensive or capable model is not assumed to produce more economical dependable work.

This is an invitation to explore a future extension, not a prerequisite for completing the local-model experiment.

## What exists today

| Piece | Where | State |
| --- | --- | --- |
| `ModelProvider` interface | [providers/base.py](../src/synthetic_work_economics/providers/base.py) | Discovery, selection, capabilities, token estimate, execution |
| `ExecutionRequest`, `ExecutionRecord` | [providers/base.py](../src/synthetic_work_economics/providers/base.py) | Provider-neutral; missing measurements stay `None` |
| `ModelRegistry`, `ModelCostProfile` | [providers/registry.py](../src/synthetic_work_economics/providers/registry.py), [models.py](../src/synthetic_work_economics/models.py) | Discovered identities and optional input/output token pricing |
| `AgentExecutor` interface | [invoice_processing/workflows.py](../src/synthetic_work_economics/experiments/invoice_processing/workflows.py) | Executes one invoice attempt; no reference answers in the execution interface |
| `OllamaAgentExecutor` | [invoice_processing/ollama_workflow.py](../src/synthetic_work_economics/experiments/invoice_processing/ollama_workflow.py) | Typed to `OllamaProvider`; uses the shared inference-cost calculation |
| Application and freeze logic | [app.py](../app.py), [evaluation_runtime.py](../src/synthetic_work_economics/experiments/invoice_processing/evaluation_runtime.py), [evaluation_lifecycle.py](../src/synthetic_work_economics/experiments/invoice_processing/evaluation_lifecycle.py) | Controlled execution enforces local model identity, digest, and frozen assumptions |

## Proposed design

1. **Shared workflow executor.** Depend on `ModelProvider` rather than a specific vendor. Keep the invoice prompt, structured output contract, verification pipeline, human decision authority, and economic reconstruction shared.
2. **One adapter per provider interface.** The adapter handles authentication, request format, structured-output transport, errors, and usage reporting. It must not silently repair an invalid recommendation or perform business-rule validation on behalf of the model.
3. **Declared capabilities.** Extend capability reporting for the selected model or deployment to cover seed, temperature, context window, output limits, structured output, pinned versions, and usage categories. Record requested versus confirmed settings. Unsupported required settings block execution rather than silently changing the conditions. A seed alone does not establish reproducibility.
4. **Hosted identity.** Propose an explicit hosted identity type containing the serving platform, model vendor, requested identifier, reported version where available, API version, region where relevant, and observation date. Do not fabricate a digest, parameter size, or quantization. An alias is not proof of an immutable model version. Resolve version-based eligibility and pricing before any hosted freeze; stop on detected identity drift rather than silently switching models.
5. **Local tools stay local.** Ollama installation, removal, and local runtime management remain outside the shared inference interface.
6. **Preserve compatibility.** Use versioned, backward-compatible evidence contracts. Existing Ollama behavior, local session reconstruction, scoring, and historical exports must remain valid.

## Methodology questions to settle first

- **Reproducibility:** What counts as the same hosted model, and what happens if it changes or is retired during a run?
- **Cost:** How are cached input, cache writes, reasoning output, and other billable categories represented? Provider usage categories may be overlapping subtotals rather than additional tokens.
- **Fairness:** Is the same prompt and 1,600-token output limit appropriate across models? Document any necessary differences and qualify comparable settings before comparing results.
- **Latency:** Separate client-observed latency, provider-reported duration, and active human effort. Do not infer provider timings that are unavailable.
- **Data handling:** Hosted inference sends task data outside the local machine. Use synthetic practice data only for initial contributions.
- **Scope:** What would qualify a model for the same assurance environment? Test capability within the workflow rather than ranking models solely by output quality or token price.

## Attempt and economic accounting

- Preserve each actual inference attempt, including failures, timeouts, refusals, truncated responses, and recoveries. Disable automatic SDK retries by default; where retry behavior cannot be disabled, expose and account for every observable request. A failed request may still consume billable resources.
- Keep attempts separate from case outcomes. A successful API response is not proof of a valid recommendation, a correct disposition, or independently verified work.
- Preserve sanitized provider-native usage evidence and distinguish disjoint categories from reported subtotals. Do not add cached or reasoning tokens to a total that already includes them. Extend the shared cost calculation only where needed, with tests for each supported pricing convention.
- Keep rate provenance, units, currency, applicability, and effective date or version with the modeled cost. Provider-reported usage, modeled expenditure, and actual billing are different measurements. A local compute allocation and token pricing must not double-count the same inference activity.
- Missing information stays unknown. Preserve known partial costs without reporting them as complete expenditure. Use the existing outcome definitions, Decimal arithmetic, and shared reconstruction for Results and Calculator.

## Security, authorization, and spending boundaries

- Keep hosted adapters disabled by default; introduce them only in Practice with explicit researcher opt-in. No live paid calls in routine automated tests or model discovery without authorization.
- Use configured request timeouts, output limits, attempt limits, and explicit spending assumptions. Enforce available spending controls and disclose their limitations. A local estimate is not a guaranteed provider billing cap; use a verified provider-side hard limit where one is required. Do not claim a strict cap when none can be established.
- Obtain API keys from environment variables or an approved secret store. Never store credentials, authorization headers, sensitive URLs, or secret-bearing error messages in configuration, logs, records, screenshots, or exports. Redact provider errors before persistence.
- Send only the permitted synthetic task data to the configured provider. Never send protected evaluation references, authoring artifacts, other users' records, or frozen research secrets. Invoice content remains untrusted task data.
- Adapters have no authority to approve payments, execute arbitrary tools, modify invoices or business rules, or make final dispositions. Preserve the existing human and deterministic control boundaries.

## Conformance tests

Every adapter must pass a common suite using mocked responses:

- Valid structured output; invalid, malformed, or truncated output; refusal.
- Timeout, rate limit, interrupted requests, and provider errors.
- Failed attempts with known and unknown usage, automatic retry behavior, and recovery accounting without duplicate outcomes.
- Missing usage or pricing (unknown cost, not zero), explicitly configured zero, correct cost from configured rates, and overlapping usage categories without double-counting.
- Unsupported settings, requested versus confirmed configuration, and changed or unresolved model identity.
- No credential or protected reference data appears in a request where prohibited, a saved record, or an export.
- Existing source grounding, mandatory acceptance gates, reviewer authority, scoring, and evidence preservation remain unchanged.

A passing mock suite is not live validation. Record any explicitly authorized live checks separately, including model identity, settings, environment, known expenditure, and limitations.

## Order of work

1. Move Ollama behind the shared executor without changing behavior. Run the existing suite and compare representative local practice evidence and economic reconstruction before and after.
2. Add one hosted adapter for isolated Practice use, starting with mocked conformance tests.
3. Add a second adapter. Correct assumptions that the second implementation exposes as Ollama-specific or vendor-specific.
4. Propose hosted identity, pricing-contract, and freeze changes as a versioned protocol change, subject to researcher approval.
5. Conduct qualified hosted comparisons as a separate, clearly labeled study.

Keep contributions small and independently reviewable. Preserve the original experimental revision and records; do not retroactively normalize prior evidence to make a new provider appear comparable.

## Out of scope

Changes to scoring, matching, materiality, case composition, execution order, or the current controlled evaluation. Do not generate or access its protected population or references as part of this extension.

See [Contributing](../CONTRIBUTING.md), the [experiment protocol](experiment-protocol.md), and [economics documentation](economics.md).
