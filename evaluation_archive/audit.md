# driftline held-out evaluation audit

## Results

The audit covered all 51 saved attempts across 17 flagged synthetic snapshots. It used the evidence and reference facts saved at each cutoff. The evaluated setup was Qwen 3.5 2B with the Day 7 v2 report prompt and v1 investigation tools and monitoring rules.

| Mode | Completed | Reference facts covered | Supported displayed observations | Median and range by load state |
|---|---:|---:|---:|---|
| SQL template | 17/17 | 34/51 | 34/34 | 0.008 s median, 0.006–0.013 s, no model |
| Fixed AI summary | 15/17 | 30/51 | 44/44 | 6.376 s median, 4.118–10.174 s, 16 warm runs |
| Adaptive AI investigation | 17/17 | 34/51 | 34/34 | 10.923 s median, 7.346–13.619 s, 17 warm runs |

The fixed AI summary also recorded one cold run at 14.447 s. Both AI modes produced structurally valid JSON on all 17 first attempts. Evidence checks still required a retry on **4/17 fixed** and **13/17 adaptive** attempts. The retry recovered two of the four fixed reports and all 13 adaptive reports.

The adaptive mode executed 17 evidence lookups and 17 additional SQL reads. The fixed AI mode executed 85 lookups and 51 additional SQL reads. Adaptive used 64 model turns and 35,532 input tokens, compared with 21 turns and 15,655 input tokens for fixed AI. These measurements cover the investigation after the initial case snapshot loaded. Sixteen held-out questions asked for a historical comparison and one asked about payment timing. The sample had zero recipient-history questions.

## Why the two fixed AI reports were incomplete

Both reports had evidence for both sides of the comparison. All five lookups completed, including the historical comparison.

| Snapshot and run | Recent incoming | Historical daily average | First draft | Retry |
|---|---:|---:|---|---|
| E007 · #30 | S$29,519.04 | S$664.32 | Omitted the historical average | Cited the historical average and omitted recent incoming |
| E030 · #58 | S$19,554.62 | S$923.24 | Omitted the historical average | Cited the historical average and omitted recent incoming |

The validator kept both reports incomplete. Neither emitted checked observations or analyst suggestions. E007 and E030 both completed in adaptive mode. Their fixed AI failures show how a repair can address the newly named gap while dropping the fact that was already present.

## Reviewer assessment

Each displayed observation was checked against its cited field, case, and cutoff. Each cited value was also checked against the reference evidence when the same source was available there. All **112/112** displayed observations matched their evidence. The two incomplete runs emitted zero observations. Fact coverage has a different denominator and keeps the predeclared facts from incomplete reports in scope. Even the completed reports consistently missed an additional reference fact, usually the 24-hour outgoing total and, on E038, the outgoing share.

| Mode | Purpose explicitly acknowledged as unverified | Completed reports with a suggested check | Grounded suggestions |
|---|---:|---:|---:|
| SQL template | 17/17 | 17/17 | 17/17, all generic invoice requests |
| Fixed AI summary | 12/15 | 11/15 | 0/11 |
| Adaptive AI investigation | 15/17 | 3/17 | 0/4 |

For this audit, a suggestion is grounded if the retrieved evidence establishes the situation it refers to and leaves the relevant detail open. The generic invoice request qualifies because the case contains posted payments with unverified purpose. It asks for documentation without naming a specific transfer. A recipient-relationship check requires a linked outgoing recipient in the retrieved evidence. A timing check requires evidence showing receipts followed by payouts in the relevant windows. Each suggestion was counted once per completed report. Rejected drafts were excluded from this suggestion tally.

- Eleven fixed AI suggestions asked about outgoing recipient relationships even though the retrieved evidence identified no linked outgoing recipient. E005 had zero observed outgoing payments in the 24-hour window.
- Adaptive suggested three recipient-relationship checks without recipient evidence. In E021 it also suggested matching receipts to payouts after fetching only the historical comparison. The timestamps needed for that check were outside the evidence it had retrieved.
- All three modes correctly reported insufficient baseline history for E008 and E032, a total of six reports. On the payment-timing case E038, the three reports cited the required window amounts. All three omitted an explicit statement that the relationship between the receipts and payouts remained unverified.

These are reviewer judgments against the supplied synthetic evidence. The check labels are predefined options and contain limited case detail. The audit records coverage and suggestion relevance separately.

## Detection and workload

The combined monitor flagged 17 of 20 held-out snapshots. It found 7/10 scripted positives and flagged 10/10 legitimate scenarios, for precision of 7/17 and recall of 7/10. R1 and the S$10,000 fixed threshold had identical outcomes on the 15 R1-eligible snapshots. Each flagged all 15. R1 was unavailable in the other five because of insufficient history. Over the 90-day synthetic dataset, 1,767 individual alerts grouped into 115 customer-day cases.

The small, purpose-built scenario sample and the dominance of baseline questions limit conclusions about detection performance and investigation quality outside this experiment.
