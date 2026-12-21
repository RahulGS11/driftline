# Running and testing driftline

[Quick start](../README.md#run-locally) · [Finchmere walkthrough](DEMO.md) · [Rule guide](RULE_OPTIMISATION.md)

## Local workspace

The default entry point is `python -m driftline.launch`. Run the commands below from the repository root with your virtual environment active, or use its Python executable directly.

| Setting | Behaviour |
|---|---|
| `--port 8503` | Choose an alternative port if 8502 is occupied. |
| `--no-llm` | Disable Ollama for the current server process. Deterministic search and manual mapping remain available. |
| `DRIFTLINE_SEED_DEMO=0` | Skip seeding an empty database. Existing imports remain intact. |
| `DRIFTLINE_OPTIMISATION_URL` | Override the default database using a SQLAlchemy URL. Use a private database dedicated to driftline. |

SQLite saves the workspace at `~/.driftline/optimisation.sqlite3`. On Windows, the home directory is `$HOME`. The database persists across checkouts and virtual environments. Use a separate database to try new rules without changing earlier work.

For an isolated example in a new PowerShell window, run the following after installing the package. Closing the window removes the environment overrides. The separate database remains on disk.

```powershell
$env:DRIFTLINE_OPTIMISATION_URL = "sqlite:///finchmere-demo.sqlite3"
$env:DRIFTLINE_SEED_DEMO = "0"
.\.venv\Scripts\python.exe -m driftline.launch --port 8503 --no-llm
```

Open [127.0.0.1:8503](http://127.0.0.1:8503). For a disposable run with no saved workspace use `python examples/replay.py`.

## Optional local AI

Start Ollama locally. Run `ollama list` and, if the configured model is missing, run `ollama pull qwen3.5:2b-q4_K_M`. Launch driftline without `--no-llm`. Select **Check again** in the lab if the model was started after the application.

- **Import.** Local checks compare sample values with the selected layout and date format. The model receives eligible column headings and field descriptions. Review each mapping before import.
- **Investigation.** The model gets the objective and validation evidence. When replay is selected it also gets aggregate workload and disposition counts. It can choose one lookup, request another, and propose up to three settings from an allowed grid. SQL scores the candidates. If the model produces invalid output or no eligible option, the report records a fallback to deterministic search.
- **Verification.** The selected settings are frozen before the held-out cohort is generated. The model does not receive held-out labels. Approval requires checks on both cohorts and an unchanged baseline version.

The client targets Ollama at `127.0.0.1:11434`. Keep sensitive identifiers out of filenames, headings, objectives, review notes and exports. Use a local model and synthetic data. The app has no multi-user authentication or production access controls.

## PostgreSQL

With Docker Compose available, run `docker compose up --build` from the repository root and open [127.0.0.1:8502](http://127.0.0.1:8502). Stop a Python server using that port first. Compose uses deterministic search and a persistent PostgreSQL volume. The example database credentials are for this isolated demo only. Stop the containers with `docker compose down`.

To use an existing private PostgreSQL instance, set `DRIFTLINE_OPTIMISATION_URL` to a `postgresql+psycopg` connection URL in the launch environment. Do not commit this URL. The archived launcher's `--database` option does not select the current workspace database.

## Run the checks

```bash
python -m pip install -e ".[test]"
python -m pytest -q --ignore=tests/test_postgres.py
python -m ruff check --select E9,F821 driftline evaluation tests examples
python -m mypy --strict driftline/rules/v2.py
python examples/replay.py
```

The [CI workflow](../.github/workflows/ci.yml) runs the offline suite on Python 3.12, 3.13 and 3.14. The model tests use controlled responses. A separate job checks the monitoring, optimisation and legacy integration paths against PostgreSQL. Use only disposable databases for these tests. The legacy suite creates and drops databases, and the optimisation fixture removes its tables after each test.

## Source map

| Directory | Responsibility |
|---|---|
| [driftline/web](../driftline/web/) | FastAPI endpoints, browser assets, file ingestion and scan evidence |
| [driftline/optimisation](../driftline/optimisation/) | Synthetic cohorts, SQL scoring, model tools, policy checks and rule versions |
| [examples](../examples/) | Fictional statement and in-memory reproduction |
| [tests](../tests/) | Import, review, evidence, backtesting and versioning checks |

The earlier Streamlit case workbench and its research outputs are preserved for reproducibility. See [archived setup](OPERATING.md) and [agent evaluation](AGENT_EVAL.md). The older R1–R3 definitions and scripted agent results belong to that experiment. For the current R001–R003 rules, use the [monitoring guide](RULE_OPTIMISATION.md).
