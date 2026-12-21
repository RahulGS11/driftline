# driftline

**Would you approve a rule that cuts 41 alerts from the review queue?**

driftline lets a financial crime analyst trace unusual payments, test a change to a monitoring rule and see which cases would slip through. In the synthetic example below, the shorter queue costs **16 additional missed cases**. driftline blocks the change.

[Download the two-minute demo (MP4, 30.5 MB)](https://github.com/RahulGS11/driftline/releases/download/v0.3.0/driftline-demo.mp4) · [Run locally](#run-locally) · [Follow the Finchmere case](docs/DEMO.md) · [Inspect the SQL](driftline/optimisation/backtest.py) · [Check the approval policy](driftline/optimisation/policy.py)

![driftline overview showing 2,352 posted transactions, six open reviews and four high-severity alerts for Finchmere Freight](docs/images/finchmere-overview.jpg)

## Follow the funds

Finchmere Freight receives **S$12,500**. Within 18 minutes, it makes three payments totalling **S$11,875**. That’s 95% of the receipt. A routine freight settlement could explain the pattern, so the analyst can ask for invoices and record the decision alongside the transaction evidence.

The [synthetic statement](examples/Finchmere_Freight.csv) has 2,400 rows. driftline skips 48 unposted entries and raises six alerts across three SQL rules. Four are high severity. The statement contains no labels that establish which alerts are correct.

## Test the rule

Rule R002 flags rapid payouts. What if the minimum outgoing share rose from 65% to 75% within the same hour? In deterministic mode, driftline compares 24 settings on **360 labelled validation windows**, freezes the selected candidate, then tests it on **360 separate held-out windows**.

| Held-out result | Current · 65% | Candidate · 75% |
|---|---:|---:|
| Alerts to review | 166 | 125 |
| False positives | 72 | 47 |
| Missed cases | 2 | 18 |
| Precision | 56.6% | 62.4% |
| Recall | 97.9% | 81.3% |

Of the 41 alerts removed, **25 were false alarms and 16 were seeded cases**. The candidate passed validation, but its held-out recall fell below the 90% floor and dropped more than five percentage points. The current version stays active.

These figures come from a reproducible synthetic benchmark. They describe this simulation only.

## Run locally

Use Python 3.12–3.14. From the folder containing `pyproject.toml`, run these commands.

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m driftline.launch
```

**macOS or Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m driftline.launch
```

Open [127.0.0.1:8502](http://127.0.0.1:8502). A new workspace starts with a 10,000-row sample. To follow the case above, [import the Finchmere file](docs/DEMO.md).

**Just want to verify the numbers?** After installation, run the command below in place of the launch command. It uses an in-memory SQLite database, reads the included CSV and runs the SQL benchmark without a model or server.

```powershell
.\.venv\Scripts\python.exe examples/replay.py
```

On macOS or Linux, use `.venv/bin/python examples/replay.py`.

## How it works

| Step | What driftline does | Source |
|---|---|---|
| Import | Checks column types, timestamps and posting status. A fingerprint ties the preview to the imported rows. | [Validation](driftline/web/imports.py) |
| Monitor | Runs velocity, rapid payout and behavioural deviation rules by account and currency. Each scan records its settings and rule versions. | [Scan queries](driftline/web/monitor.py) |
| Investigate | Optional local Ollama selects evidence, can request another lookup and proposes up to three allowed settings. Deterministic search covers the full grid. | [Investigation](driftline/optimisation/investigate.py) |
| Verify | SQL computes the metrics. The same four checks apply on validation and held-out data. | [Backtest](driftline/optimisation/backtest.py) · [Policy](driftline/optimisation/policy.py) |
| Decide | An analyst can approve an eligible change against the current baseline. Approval creates a new version. Previous scans retain their evidence. | [Decision record](driftline/optimisation/store.py) |

driftline is a **single-user prototype** for synthetic or de-identified historical files. The Python backend runs FastAPI on loopback and stores data in SQLite through SQLAlchemy. PostgreSQL is available through Docker Compose. Keep the workspace private and use synthetic data for demonstrations. An alert is a reason to investigate, never proof of financial crime.

[Setup, optional Ollama and tests](docs/DEVELOPMENT.md) · [File formats and rule definitions](docs/RULE_OPTIMISATION.md) · [Regression test for the demo](tests/test_finchmere.py)

Built by **Rahul G.S.**
