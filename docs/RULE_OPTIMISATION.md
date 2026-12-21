# Monitoring and optimisation guide

## Transaction files

Use a file up to 8 MB and 20,000 rows. The import wizard previews the file, guesses mappings, validates every row, and commits a consistent dataset and first scan together. Reimporting the same normalised dataset opens the existing dataset. Each import is a separate historical ledger. Include the full history you want the rules to consider in the same export.

| Layout | Required | Optional |
|---|---|---|
| Transfers | Sending account, receiving account, transaction timestamp, positive amount | Transaction ID, currency, status, sending-account segment |
| Account statement | Statement account, transaction timestamp, amount | Transaction ID, debit/credit, counterparty, currency, status, account segment |

Use ISO timestamps with offsets when available. The wizard accepts explicit day-first or month-first slash dates and applies the selected local time zone to unzoned times. For statements without a debit/credit column, negative amounts are debits and positive amounts are credits. Zero amounts, invalid timestamps and duplicate IDs require repair before import. Pending, declined and reversed rows are skipped when a posting status is mapped. The ledger retains posted rows and displays amounts in the original currency.

## Monitoring rules

| Rule | Detection logic | Parameters |
|---|---|---|
| R001 · Transaction velocity | Triggers when rolling transaction count is strictly greater than the count threshold. | Lookback and count in the Lab. Minimum transaction amount and severity on scan. |
| R002 · Rapid movement of funds | Triggers on eligible incoming payments followed by multiple outgoing payments with a sum that reaches a configured fraction of the receipt. | Horizon and fraction in the Lab. Minimum receipt, minimum outgoing payments and severity on scan. |
| R003 · Behavioural deviation | Triggers when an outgoing amount reaches a multiple of the account's previous outgoing mean. The baseline contains only earlier transactions. | Lookback and multiplier in the Lab. Minimum history size and severity on scan. |

All comparisons run per account and currency. Monetary scan floors use the imported currency units. Self-transfers remain visible in the ledger and do not enter rule totals. Each rule uses one alert per 30-minute account window per currency in an imported scan. The alert links its first qualifying trigger and supporting ledger rows. For rapid movement, the alert's trigger is the incoming receipt and the supporting rows come from the configured subsequent horizon. The rule detects a value and timing relationship.

A scan stores the selected rules, version IDs, configuration, overrides and evidence. Later scans keep earlier results addressable in **Alert Queue** and **Audit Centre**. Analyst dispositions apply to individual alert snapshots.

## Benchmark and review

The synthetic transaction demo covers 90 days, 1,000 simulated account IDs and three types of activity. Separate reproducible labelled cohorts for each rule support development, validation, and held-out scoring. SQL detects from ledger features, then joins episode labels for scoring. It calculates confusion counts, precision, recall, and false-positive rates overall and by segment. The held-out cohort is generated separately after the candidate is frozen. Model requests and manual comparison tools never receive held-out evidence.

The manual Lab compares baseline and candidate parameters on development or validation. A formal investigation selects from validation results, freezes the configuration and checks it against held-out examples. Both stages require fewer alert windows, at least 90% recall, no more than a 5 percentage-point recall loss and at least a 2 percentage-point precision gain versus the current rule. The assessment compares exact rates derived from confusion counts. The UI rounds only for display. The report shows reviews, true positives, false positives, false negatives, true negatives, precision, recall, false-positive rate, segment results and missed episodes. On imported data, the replay compares review workload and shows recorded dispositions. It uses the synthetic benchmark for the approval gate.

A rule approval is atomic and requires a current baseline version. The record keeps the old and candidate configurations, evidence, metric comparisons, reviewer notes and UTC timestamps. Future scans use the new active version. Prior scan snapshots retain their original versions. Historical decisions retain the policy under which they were made. A pending proposal evaluated under an earlier policy requires a fresh investigation before approval.

Model attempt counts, completed evidence-grounded runs, and held-out pass counts appear in Audit Centre. Numeric claims are rendered directly from backtest results. The model may ask for one additional validation lookup before selecting configurations. All tool choices and candidate parameters are checked against allowlists. SQL generates the evidence, and the approval endpoint independently rechecks the saved candidate, its evaluation and its baseline. Investigations run locally.

## Scope and reproducibility

driftline scans historical files on import or on demand. It is a single-user sandbox for synthetic or de-identified records. Benchmark metrics reflect its seeded cases, and the same held-out cohorts make the demonstration reproducible. The imported ledger has no episode labels, so its alert volume and review dispositions are distinct from benchmark precision and recall.

Use `python -m pytest -q` after installing `.[test]`. The monitoring tests exercise SQLite by default. Set `DRIFTLINE_TEST_MONITOR_URL` to a scratch PostgreSQL database to exercise the same routes using PostgreSQL.
