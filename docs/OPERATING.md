# Operating driftline

This guide covers the archived Streamlit replay. See the [current workspace guide](../README.md) for the browser workbench and Docker setup.

## Local PostgreSQL and optional Ollama

Run from the repository root. Start PostgreSQL first. The launcher prompts for the PostgreSQL password and defaults to the `postgres` role. Use `DRIFTLINE_DB_USER`, `DRIFTLINE_DB_HOST` and `DRIFTLINE_DB_PORT` for a different local setup.

Bash:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[legacy,test]'
.venv/bin/python -m driftline.launch --legacy --no-llm
```

PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[legacy,test]"
.\.venv\Scripts\python.exe -m driftline.launch --legacy --no-llm
```

For the local model, start Ollama, pull `qwen3.5:2b-q4_K_M`, then launch without `--no-llm`. Add `--discovery` to enable the new prompt. A movement job with a linked payout will attempt the multi-step follow-up. To try the v2 rules with a clean database while keeping prior runs, use `--rules v2 --database driftline_live_v2`. A second app can use `--port 8503`. Set a different database name to replay the same input in an independent experiment.

## Import payments

Open **Payments** and upload CSV, TSV, XLSX or a JSON array. Map sender and receiver, or map a statement account, counterparty and debit/credit direction. Choose the timestamp format and timezone. Review the normalized preview and correct rejected rows before approving. The importer expects completed SGD transfers with unique IDs, known accounts and usable timestamps. With Ollama available, **Suggest columns with Qwen** sends only header names to the local model. In scripted mode, use the built-in mapping hints and review the mapping manually.

The intake commits each timestamp group together with its alerts and jobs. Duplicate IDs with changed details fail. A new event at or before the committed marker fails. **Stop** prevents the next group from starting, and an in-flight draft may finish. Resume pending work with **Run pending AI**. Analyst decisions remain a separate action.

## Tests and evaluation

Run `python -m pytest -q` for the offline tests. The PostgreSQL suite uses disposable databases on an isolated service when `DRIFTLINE_TEST_POSTGRES=1` and `DRIFTLINE_DB_PASSWORD` are set. Python 3.12 is the minimum in the package metadata. CI also checks 3.13 and 3.14.

Run `make eval` for the archived evidence, v2 comparison, stress set and scripted agent run. Without Make, run the four Python module commands from the Makefile. `make agent-eval` runs the separate Ollama study. The archive carries the earlier v1 results.
