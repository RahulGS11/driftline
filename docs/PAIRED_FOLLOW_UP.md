# Paired payout investigations

> **Archived experiment.** This document covers the earlier case workbench. See the [current monitoring and rule guide](RULE_OPTIMISATION.md) for the browser workspace.

Both demo cases begin with S$30,000 in receipts and S$27,000 in outgoing value. The smaller payout is the latest in both cases. The investigation ranks eligible linked recipients by outgoing amount across the cutoff's 24-hour window and picks the largest. The share calculation uses all outgoing payments in that window.

| Case | What the history tool returns | Next lookup | Analyst follow-up |
|---|---|---|---|
| 901 | Three prior payments in a fully observed window | Check their intervals | Reconcile the payout with the observed weekly schedule and supporting records. |
| 902 | Zero prior payments in a fully observed window | Measure the recipient's share of outgoing value | Request the invoice or settlement record that supports this payout. |

Three prior payments with two successive intervals of six to eight Singapore calendar days qualify as a weekly cadence for this prototype. The agent also handles irregular histories and incomplete observation windows. Those paths call for examining the prior records or obtaining missing history. A cadence match helps choose a review step. The analyst still establishes commercial purpose.

The application retrieves the movement figures before planning and counts that lookup in every workflow. The planner receives the outgoing lookup, then the recipient history tool, then a choice of cadence or payout share when further evidence is needed. Ollama selects tools. A shared reporting policy derives the next action from the verified evidence and renders it directly. Targeted history requires the largest recipient ID from an earlier tool result. Branch-specific tools require the prior history on an earlier turn. The validator attaches only cited facts from the correct case and cutoff. A stopped or unsupported investigation leaves a manual-review action and its trace.

## Run the pair

In the local app, open **Evaluation → Paired payout investigations** and click **Run paired investigations**. With `--no-llm`, the UI shows the scripted walkthrough. With the local model up, it runs the two real model investigations. Launch the archived interface with `--legacy --discovery` to enable the same payout workflow on newly queued movement jobs with a linked recipient.

From the project folder:

```powershell
.\.venv\Scripts\python.exe -m evaluation.paired_follow_up --pair --scripted
.\.venv\Scripts\python.exe -m evaluation.paired_follow_up --pair
.\.venv\Scripts\python.exe -m evaluation.paired_follow_up
```

The third command runs the held-out fixtures. Keep the local Ollama model available for the commands without `--scripted`. Use `--model` to test a different installed model.

## Evaluation

The study records the model digest and saves the case-level action and required branch before each run. The 16 held-out fixtures vary recipient IDs, payout amounts and history across four scenarios. The primary result is the share of cases with the expected next action, the right recipient and the required evidence. All workflows use the same reporting policy, so the result measures the adequacy of evidence collection. Secondary results include fallback rate, calls, unnecessary calls and median and 95th-percentile elapsed time. The review packet removes workflow labels; its separate key allows unblinding after review. The automated score applies the prespecified rubric. A human reviewer can use the packet to judge usefulness independently.

All workflows start with the same payment summary and use the same scoped tools. The fixed bundle retrieves both branches. The rules-routed control uses the observed history to choose a branch. The scripted client demonstrates the agent interface and records a controlled path.

| Offline dry run | Correct grounded follow-ups | Mean tool calls |
|---|---:|---:|
| Fixed tool bundle | 16/16 | 5.00 |
| Rules-routed control | 16/16 | 3.75 |
| Scripted client | 16/16 | 3.75 |

These are fixture and harness results. Collect the Ollama runs before attributing an improvement to the model. Inspect failures and disagreements against the rules-routed control before changing the rubric.

The CLI writes results, rubric, anonymized review packet and unblinding key under `evaluation/results`. Paired demo fixtures and held-out fixtures have separate output prefixes.
