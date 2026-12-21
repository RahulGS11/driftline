# Transaction monitoring patterns

> **Archived experiment.** This document covers the earlier case workbench. See the [current monitoring and rule guide](RULE_OPTIMISATION.md) for the browser workspace.

A trigger asks an analyst to review an account. Its meaning depends on the customer's normal activity and the commercial explanation.

| Rule | v1 trigger | Why an analyst might look | Common legitimate explanations |
|---|---|---|---|
| R1 · Unusual value spike | At least S$10,000 incoming over 24 hours and at least five times the prior 30-day daily mean. A missing or zero baseline is unavailable. | A step change in receipts could warrant checking where the funds came from and how it fits the customer profile. | Seasonal sales, a large invoice, a new sales channel, a bulk settlement. |
| R2 · Fan-in | At least S$10,000 received from at least eight payer accounts in two hours. | A burst from many sources may warrant checking whether they share a legitimate payment purpose. | Marketplace collections, group purchases, a payment processor posting a batch. |
| R3 · Pass-through | At least S$10,000 received in the first hour of a two-hour window, followed by outgoing payments in the second hour worth at least 80% of that amount. | Timing can guide a review of the related payment records and counterparties. One time window cannot establish that the same funds moved through. | Supplier settlements, payroll, a marketplace paying merchants. |

The v1 thresholds are round synthetic test values. V2 kept the v1 windows, evaluated a grid on the original development split, and froze the choice before reading the held-out results. Business-category expectations come from the simulator's routine receipt ranges and payer counts. For accounts in unfamiliar categories, the rule uses its general floor. V2 uses the same timestamps as v1. The sweep maximized development recall minus false-positive rate, with fewer false positives as the tiebreaker. Each first qualifying rule fires independently within a customer-day. A repeat needs a 25% increase in at least one of that rule's tracked drivers relative to its last emitted alert.

R3 found none of the scripted positives at the archived cutoffs. In the replay, nine had less than the required outgoing share, while the remaining case had less than the required incoming amount in the first hour. The script publishes the two window totals for each missed case. A “receipts then payouts” label can be valid within the simulation even when its events straddle this specific window differently.

In Singapore, MAS Notice 626 and its accompanying guidelines place transaction monitoring within banks' ongoing review of business relationships, where expected account activity and the customer's risk matter. driftline is a synthetic portfolio exercise. [MAS Notice 626](https://www.mas.gov.sg/regulation/notices/notice-626) · [MAS Guidelines to Notice 626, §6-10](https://www.mas.gov.sg/-/media/amld-amendments---30-june-2025/guidelines-to-mas-notice-626.pdf#page=23)
