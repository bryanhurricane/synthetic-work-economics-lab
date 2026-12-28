# Provider extension proposal

**Status:** Proposal. Not implemented and not part of the current experiment.
**Written against:** commit `16a9732`

## Goal

Evaluate hosted models (for example OpenAI, Anthropic, Google, or models served through Amazon Bedrock) alongside local Ollama models, without changing the invoice rules, scoring, or economic definitions.

The research question this would open: when does a higher per-token price pay for itself through less review and correction?

## What exists today

| Piece | Where | State |
| --- | --- | --- |
| `ModelProvider` interface | `providers/base.py` | Discovery, selection, capabilities, token estimate, execution |
| `ExecutionRequest`, `ExecutionRecord` | `providers/base.py` | Provider-neutral; missing measurements stay `None` |
| `ModelRegistry`, `ModelCostProfile` | `providers/registry.py`, `models.py` | Token pricing by input and output rate |
| `AgentExecutor` interface | `invoice_processing/workflows.py` | One `execute` call, no access to reference answers |
| `OllamaAgentExecutor` | `invoice_processing/ollama_workflow.py` | Typed to `OllamaProvider` |
| Application and freeze logic | `app.py`, `evaluation_runtime.py`, `evaluation_lifecycle.py` | Assume local Ollama behavior and identity |

## Proposed design

1. **One executor for all providers.** It depends on `ModelProvider`, and keeps the prompt, output contract, and cost calculation shared.
2. **One adapter per vendor.** The adapter handles authentication, request format, structured output, errors, and usage reporting.
3. **Declared capabilities.** Each adapter states whether it supports seed, temperature, context window, structured output, pinned model versions, and which token categories it reports. The lab records an unsupported setting as unsupported, or blocks the run. It never silently drops one.
4. **Hosted model identity.** Freeze currently requires a digest, quantization, and parameter size. Hosted models need a separate identity type: platform, model vendor, dated model version, region where relevant, and access date. Do not fill the local fields with placeholders.
5. **Local tools stay local.** Ollama model installation and removal remain outside the shared interface.

## Methodology questions to settle first

- **Reproducibility:** providers can change or retire models. What counts as the same model, and what happens if it changes mid-run?
- **Cost:** how are cached and reasoning tokens priced? The current records have no separate fields for them.
- **Fairness:** is the same prompt and 1,600-token output limit appropriate across models?
- **Latency:** network time is part of client latency. Report it separately from provider-reported duration where possible.
- **Data handling:** invoices leave the machine. Synthetic data only, unless a separate data review approves otherwise.
- **Secrets:** API keys come from the environment or a secret store, never from frozen configurations, records, or exports.

## Conformance tests

Every adapter must pass the same tests with mocked responses:

- Valid structured output
- Invalid or truncated output
- Refusal
- Timeout and rate limit
- Missing usage data (cost stays unknown, never zero)
- Correct cost from recorded usage and configured rates
- Unsupported setting is recorded or blocked
- No credential appears in any record or export

A passing mock suite is not live validation. Record live checks separately.

## Order of work

1. Move Ollama behind the shared executor with no change in behavior. All existing tests pass.
2. Add one hosted adapter, Practice only.
3. Add a second. Fix whatever the second one shows is Ollama-shaped or vendor-shaped.
4. Propose hosted identity and freeze changes as a versioned protocol change, subject to researcher approval.
5. Run hosted comparisons as a separately labeled study.

## Out of scope

Changes to scoring, matching, materiality, case composition, or execution order. See `CONTRIBUTING.md`.
