# Can the agent earn its extra steps?

> **Archived experiment.** This document covers the earlier case workbench. See the [current monitoring and rule guide](RULE_OPTIMISATION.md) for the browser workspace.

Here, agentic means a bounded loop. The model chooses a read-only tool, sees the result, then decides whether another lookup would help. The application pins the case and cutoff, validates fact IDs, and saves a draft. The analyst makes the decision.

## Protocol

The seeded manifest records each case's required tool and arguments, ordered dependencies and reference facts before any run. The four question types cover baselines, fund movement, recipient history and a three-step pass-through follow-up. There are 15 cases per type. Some baseline questions add a customer-profile lookup, some have insufficient history, and movement questions include recipient-history decoys. Payout order and account ID order vary independently.

Each case runs under SQL template, fixed summary, the legacy `day7-v2` prompt, the new `day8-v1` discovery prompt and the discovery prompt with its reminder disabled. The fixed modes fetch the same broad bundle. Every model condition uses the same fact-ID validator, model and model options. The legacy condition receives linked IDs. The discovery condition only accepts a targeted lookup after an earlier turn returned that ID in an outgoing payment result. No-ID lookups can confirm that there are no linked recipients. The hint is deliberately non-identifying. The existing limits of six planning turns, five completed lookups, two rejections and 120 seconds remain in use.

The fixture provider shares tool argument and case-scope checks with the application. It returns synthetic evidence without timing real database reads. Success means that the right lookup ran, in the right order where required, and the outcome metrics separately check whether its facts reached the checked report. Finding the right fact in an aggregate lookup can earn fact coverage while missing the exact requested discovery path. Precision counts completed required calls once, with all attempted calls in the denominator. Early stopping means evidence remained missing. Late stopping means the plan kept going after retrieving the last required item. A separate precision score captures calls that were unnecessary before that point. Wilson intervals summarize descriptive rates. Lookups within a case are correlated, so case-level rates for completion, order and discovery are the primary interval estimates.

## Measured dry run

These are **scripted test results**. The fake client follows prewritten paths and deliberately stops early on the no-reminder multi-step cases. The test checks scoring and control flow. It cannot tell us how a real model would plan, whether the hint would help it, or how much a live model would cost.

| Question | SQL template | Fixed summary | Legacy adaptive | Discovery | Discovery, no reminder |
|---|---:|---:|---:|---:|---:|
| Baseline | 20/20 · 90 | 20/20 · 90 | 20/20 · 20 | 20/20 · 20 | 20/20 · 20 |
| Movement | 15/15 · 110 | 15/15 · 110 | 15/15 · 15 | 15/15 · 15 | 15/15 · 15 |
| Recipients | 40/40 · 110 | 40/40 · 110 | 40/40 · 40 | 40/40 · 40 | 40/40 · 40 |
| Multi-step | 45/45 · 120 | 45/45 · 120 | 45/45 · 45 | 45/45 · 45 | 15/45 · 15 |

Each cell shows **required lookups retrieved / required · total lookups attempted**. The saved per-run metrics also include completion, facts covered, anchored suggestions, model turns, rejected calls, retries, token counts and latency by load state. The scripted client outputs zero usage tokens. Those fields carry model measurements only in an Ollama run.

Worked trace from the first multi-step fixture, case 46.

1. The scripted client selects `analyse_fund_movements` and gets the two window amounts.
2. It signals ready. The runner asks once for the missing evidence without supplying a recipient ID.
3. The client selects `get_transaction_history(direction="outgoing")` and sees the latest linked recipient.
4. It selects `get_counterparty_history(account_id=…)` with that returned ID. The checked report cites the prior-payment count.
5. The no-reminder condition uses the same first call and stop signal. It ends incomplete, with the movement lookup logged and both follow-up lookups missing.

## Verdict

The archived real-model experiment showed fewer lookups than fixed summary while taking longer and doing no better than the SQL template on fact coverage. The new dry run verifies that the discovery loop can follow a dependent path and that the evaluator catches a stop before discovery. A local Ollama run is still needed to measure whether the model actually chooses that path, needs the reminder, saves lookups or improves completion at a reasonable cost.

Run `python -m evaluation.agent_eval --scripted` for the deterministic exercise. Run `python -m evaluation.agent_eval` with the local model ready to collect paired observations. Use `--cold` for a separate unload-before-each-run experiment. The command records the Ollama model digest, manifest hash, configuration and raw traces in `evaluation/results/agent_*.json`.
