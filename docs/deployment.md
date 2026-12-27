# Installation and operation

## Python setup

The package metadata requires Python 3.11 or newer. From the repository root:

```bash
python3 -m venv .venv
```

Activate the environment (`source .venv/bin/activate` on macOS/Linux or `.venv\Scripts\Activate.ps1` in Windows PowerShell), then install:

```bash
python -m pip install -e ".[dev,workbench]"
```

Run the application with `streamlit run app.py`. Stop it with Ctrl+C. Run tests with `python -m pytest -q`.

## Local session storage

The default session location is `~/.synthetic-work-economics-lab/workbench`, outside the repository and separate from the parent project's `~/.synthetic-work-economics/workbench`. `SWE_WORKBENCH_DIR` selects a different directory. The lab does not migrate or modify records in the parent project's directory. Keep the lab directory private and back it up according to the researcher's records policy. Do not commit session files or downloaded evidence exports.

Completed decisions are locked. Deletion is restricted to eligible incomplete practice sessions and uses the application's protected deletion path. Do not remove records manually while the workbench is running.

## Ollama setup

Ollama is optional for Overview, Calculator, Demonstration, and Manual Practice. Agent-assisted Practice uses the endpoint configured by `SWE_OLLAMA_BASE_URL`, defaulting to `http://localhost:11434`.

Install Ollama using its [official download page](https://ollama.com/download) and official platform instructions. Model Manager can read installed inventory and presents explicit model-operation controls. The app does not install or remove a model without user action. No model installation is part of this repository's setup procedure.

## Container operation

The Dockerfile runs Streamlit as a non-root user and places session data in `/data/workbench`. Build and run examples are in the root README. The default image base is `python:3.12-slim`.

The Dockerfile is included but no Docker engine was available for this extraction's clean-environment check. Windows-native operation, Linux-native operation, and ARM64 container execution are not claimed as verified here. Validate endpoint reachability, storage permissions, and architecture-specific image support on the target system.

## Public and evaluation boundaries

The public-mode and evaluation controls are part of the application. Practice fixtures are authored synthetic cases; evaluation remains locked and no formal artifacts are included. A clean install starts with empty local session storage and does not import any researcher's historical records.
