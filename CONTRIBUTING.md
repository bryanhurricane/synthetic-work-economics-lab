# Contributing

Contributions that improve reproducibility, measurement clarity, and safe practice are welcome. Useful contributions include:

- Reproducible defect reports with the synthetic input, expected behavior, observed behavior, and relevant logs or measurements with private data removed.
- Independent validation of manual and agent-assisted practice workflows.
- Platform compatibility checks, including installation, storage, and deployment behavior.
- Alternative model, provider, and assurance configurations, clearly labeled with the environment and settings used.
- Critical review of economic assumptions, uncertainty, and measurement limits.
- Exploration of whether the framework applies to other operational domains.

For hosted-model contributions, see the [provider extension proposal](docs/provider-extension.md). Start with isolated mock tests and Practice; hosted providers remain outside the current controlled experiment.

Practice observations and software tests must be labeled as practice evidence. They are not controlled experimental findings and must not be presented as such.

Changes to scoring, behavioral materiality, matching criteria, case composition, execution order, or other experimental methodology must be easy to identify in the proposed change and remain subject to researcher approval. Preserve the existing experimental baseline when proposing an extension; describe the proposed deviation and its effect rather than silently changing the protocol.

Do not submit historical session records, credentials, model weights, private research material, or evaluation artifacts. Report suspected exposure privately to the researcher instead of opening a public issue containing the material.

Before submitting a code change, install the development and workbench extras and run:

```bash
python -m pytest -q
python -m compileall -q src app.py tests
```

Keep pull requests focused and include the exact commands and results for validation performed. Distinguish mocked-provider checks from live-provider and browser observations.
