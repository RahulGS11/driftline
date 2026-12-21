# Follow the Finchmere Freight case

[Back to driftline](../README.md) · [Sample CSV](../examples/Finchmere_Freight.csv) · [Automated replay](../examples/replay.py)

This walkthrough uses fictional companies and payments. The question is whether tightening a rapid-payout rule would save analysts time without hiding important cases.

## 1. Import the statement

Start the [local workspace](../README.md#run-locally) and choose **Import transactions**. Open `examples/Finchmere_Freight.csv` from your checkout. The first-run sample already in the workspace is a different dataset.

Choose **Statement · account activity**, **Singapore time (UTC+08:00)**, **DD/MM/YYYY** and **SGD**. Confirm these settings before requesting suggestions. You can fill the fields manually with or without Ollama.

| driftline field | CSV column |
|---|---|
| Transaction ID | Booking Ref |
| Statement account | Statement Account |
| Debit or credit | Leave blank. The amount is signed. |
| Counterparty | Counterparty Name |
| Transaction time | Effective On (SGT) |
| Amount | Net Movement |
| Currency | CCY |
| Posting status | Settlement State |
| Account segment | Business Line |

**Export Date** is the day the file was created. Using it as the event time would collapse the payment history into a single day. Leave that column and Narrative unmapped.

Choose **Validate mapping**. Expect **2,352 valid**, **48 unposted skipped** and **0 errors**. Choose **Import and scan**.

## 2. Investigate a payout

On a fresh database, the scan produces two alerts per rule. All six start open. **Needs attention** counts the four high-severity alerts that are still open.

Choose **Review now** and open **R002 · Finchmere Freight**. The queue lists the oldest high-severity item first.

![R002 evidence showing a receipt of S$12,500, three outgoing payments and the analyst decision form](images/finchmere-evidence.jpg)

| Singapore time on 20 November 2026 | Entry | Amount |
|---|---|---:|
| 10:00 | Received from Moonrill Imports | +S$12,500 |
| 10:04 | Paid Veyra Marine | −S$4,700 |
| 10:11 | Paid Orris Quay | −S$4,000 |
| 10:18 | Paid Fallowline Charter | −S$3,175 |

The interface displays UTC, so the receipt appears at 02:00. The amounts and timing warrant a review. The ledger alone cannot tell us whether those payments settled legitimate invoices.

To reproduce the review, choose **Needs information**, enter `Demo analyst` as reviewer and use this note.

> Three outgoing payments totalled S$11,875 within 18 minutes of the receipt. Request the freight invoices and match each amount and beneficiary to the settlement records.

Save the disposition. The high-severity open count drops to three. The scan still contains six alerts.

## 3. Test a rule change

Open **Optimisation Lab → AI investigation** and select **R002 · Rapid movement of funds**. Choose **Deterministic search** to reproduce the full comparison. Leave **Compare with Finchmere_Freight.csv** checked. Enter this objective and choose **Run investigation**.

> Can we reduce false alarms from routine supplier settlements while keeping recall above 90%? Check the effect of raising the one-hour payout threshold from 65% to 75%.

The grid contains four horizons and six payout shares. The deterministic search evaluates all 24 combinations regardless of the wording of the objective. To explore the agent's choices, repeat with [Local Ollama](DEVELOPMENT.md#optional-local-ai). Its evidence requests and shortlisted settings may vary.

| Data | Purpose | Expected result with the original rules |
|---|---|---|
| Finchmere statement | Replay the effect on review workload | 2,352 posted transactions, six alerts across all rules |
| Validation | Select a candidate on 360 labelled R002 windows | 145 → 122 alerts, 97.5% → 96.25% recall |
| Held out | Test the frozen candidate on 360 other labelled R002 windows | 166 → 125 alerts, 97.92% → 81.25% recall |

![Held-out results showing lower workload and improved precision, with both recall checks failing](images/held-out-checks.jpg)

The interface rounds percentages for display. On the held-out set the baseline catches 94 of 96 seeded cases. The candidate catches 78. It fails both the 90% minimum recall and the five-point limit on recall loss.

## 4. Record the decision

Approval is blocked. Choose **Reject**, enter `Demo analyst` and record why the current rule should stay active.

> The candidate removes 25 false positives but misses 16 additional seeded cases. Recall falls below the 90% minimum. Retain the current 65% payout threshold.

Open **Audit centre** to inspect the investigation and export its JSON. Re-importing identical data reopens the existing dataset and preserves past reviews. Your numbers can differ after previous rule approvals or reviews. The command in the [quick start](../README.md#run-locally) always uses a fresh in-memory database.

## Why the result changes

The [synthetic generator](../driftline/optimisation/fixtures.py) deliberately varies the activity between cohorts. Seeded positive R002 cases draw a target payout share starting at 78% in validation and 70% in the held-out set. A 75% cutoff can therefore miss more of the latter. This designed shift illustrates the risk of relying on validation results alone. Repeating the same seeded test does not supply fresh evidence of real-world performance.
