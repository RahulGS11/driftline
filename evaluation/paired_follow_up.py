"""Run discovery and a fixed workflow on synthetic payouts with equal alert totals."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import median

from driftline.investigation.follow_up import CADENCE_TOOL, PROMPT, SHARE_TOOL, TASK
from driftline.investigation.payout_tools import PAYOUT_TOOL_SCHEMA, PayoutTools
from driftline.investigation.runner import HOST, MODEL, investigate, local_client
from driftline.investigation.scripted import ScriptedClient, tool_call
from driftline.investigation.tools import TOOLS, envelope
from evaluation.agent_eval import RESULTS, write_json
from evaluation.agent_metrics import wilson

CUTOFF = datetime.fromisoformat("2026-12-11T10:45:00+08:00")
EXPECTED = {
    "weekly": ("reconcile_schedule", CADENCE_TOOL),
    "new_in_covered_window": ("request_payout_documentation", SHARE_TOOL),
    "irregular": ("review_prior_payments", CADENCE_TOOL),
    "incomplete_history": ("obtain_history", None),
}


@dataclass(frozen=True)
class Fixture:
    case_id: int
    variant: str
    primary_id: int
    other_id: int
    primary_amount: int
    prior_offsets: tuple[int, ...]


def paired_demo():
    return [
        Fixture(901, "weekly", 872, 241, 24_000, (7, 14, 21)),
        Fixture(902, "new_in_covered_window", 872, 241, 24_000, ()),
    ]


def held_out():
    rng = Random(20261218)
    cases = []
    for index, variant in enumerate(EXPECTED):
        for peer in range(4):
            primary, other = rng.sample(range(100, 999), 2)
            offsets = {
                "weekly": (peer + 2, peer + 9, peer + 16),
                "new_in_covered_window": (),
                "irregular": (3, 9 + peer, 23),
                "incomplete_history": (3,) if peer % 2 else (),
            }[variant]
            cases.append(Fixture(1001 + 4 * index + peer, variant, primary, other,
                                 rng.randrange(18_500, 25_500), offsets))
    return cases


class SyntheticPayoutTools(PayoutTools):
    """Use the live ranking, history shape, cadence and payout-share calculations."""

    def __init__(self, fixture):
        self.fixture = fixture
        report = {
            "case_id": fixture.case_id, "as_of": CUTOFF.isoformat(),
            "payment_facts": {"incoming_sgd": 30_000, "outgoing_sgd": 27_000},
            "recipient_history": {
                "recipient_count": 2, "full_window_observed": fixture.variant != "incomplete_history",
                "start_exclusive": (CUTOFF - timedelta(days=31)).isoformat(),
                "end_inclusive": (CUTOFF - timedelta(days=1)).isoformat(),
                "preview": [
                    {"account_id": fixture.primary_id, "observed_prior_payments": len(fixture.prior_offsets),
                     "observed_prior_total_sgd": len(fixture.prior_offsets) * 21_000},
                    {"account_id": fixture.other_id, "observed_prior_payments": 2,
                     "observed_prior_total_sgd": 6_200},
                ],
            },
            "customer": {"business_category": "wholesale", "description": "Synthetic office supplier",
                         "observed_from": (CUTOFF - timedelta(days=60)).isoformat()},
        }
        super().__init__(None, report, CUTOFF, case_id=fixture.case_id)

    def rule_evidence(self, rule_id):
        if rule_id != "R3":
            return envelope(self.report, "HISTORY", {"baseline_available": True, "prior_daily_incoming_sgd": 1_000})
        return envelope(self.report, "MOVEMENT", {
            "first_hour_incoming_sgd": 30_000, "second_hour_outgoing_sgd": 27_000, "outgoing_share_percent": 90,
        })

    def transaction_history(self, direction):
        outgoing = direction == "outgoing"
        # The smaller payout is the most recent. Recipient discovery must rank by value.
        rows = [{"receiver_account_id": row["account_id"]} for row in reversed(self.outgoing_breakdown())] if outgoing else []
        return envelope(self.report, f"TX-{direction.upper()}", {
            "observed_payment_count": 2 if outgoing else 8,
            "observed_payment_total_sgd": 27_000 if outgoing else 30_000,
        }, {"preview": rows})

    def outgoing_breakdown(self):
        return [{"account_id": self.fixture.primary_id, "amount": self.fixture.primary_amount},
                {"account_id": self.fixture.other_id, "amount": 27_000 - self.fixture.primary_amount}]

    def prior_dates(self, account):
        offsets = self.fixture.prior_offsets if account == self.fixture.primary_id else (5, 11)
        return [(CUTOFF - timedelta(days=offset)).isoformat() for offset in offsets]


def run_fixture(fixture, *, model=MODEL, scripted=False, fixed=False, routed=False):
    if fixed or routed or not scripted:
        factory = local_client
    else:
        _, branch = EXPECTED[fixture.variant]
        calls = [
            ("get_transaction_history", {"direction": "outgoing"}),
            ("get_counterparty_history", {"account_id": fixture.primary_id}),
        ]
        if branch:
            calls.append((branch, {"account_id": fixture.primary_id}))
        client = ScriptedClient([[tool_call(*call)] for call in calls])
        factory = lambda _: client
    return investigate("sql_template" if fixed or routed else "adaptive_agent", TASK, SyntheticPayoutTools(fixture),
                       PAYOUT_TOOL_SCHEMA, TOOLS, prompt_version=PROMPT, model=model, client_factory=factory, route_fixed_follow_up=routed)


def score(fixture, run):
    expected_action, branch = EXPECTED[fixture.variant]
    assessment = run["report"]["follow_up"]
    executed = [step["tool_name"] for step in run["trace"] if step["status"] == "completed"]
    needed = {"analyse_fund_movements", "get_transaction_history", "get_counterparty_history"}
    basis = {ref["evidence_id"] for ref in assessment["references"]}
    grounded = f"RECIPIENT-{fixture.primary_id}" in basis
    if branch:
        prefix = "CADENCE" if branch == CADENCE_TOOL else "PAYOUT-SHARE"
        grounded = grounded and f"{prefix}-{fixture.primary_id}" in basis
    if branch is not None:
        needed.add(branch)
    return {
        "correct": run["status"] == "completed" and assessment["action"] == expected_action
        and assessment.get("account_id") == fixture.primary_id and grounded,
        "fallback": assessment["source"] == "fallback",
        "calls": len(run["trace"]), "unnecessary_calls": len(run["trace"]) - len(set(executed) & needed),
        "elapsed_ms": run["elapsed_ms"],
    }


def blinded_rows(runs):
    packets, key = [], {}
    shuffled = list(runs)
    Random(1783).shuffle(shuffled)
    for index, row in enumerate(shuffled, 1):
        identifier = f"review-{index:03d}"
        follow_up = row["run"]["report"]["follow_up"]
        packets.append({"review_id": identifier, "case_id": row["case_id"], **{
            key: value for key, value in follow_up.items() if key != "source"
        }})
        key[identifier] = row["workflow"]
    return packets, key


def metrics(rows):
    latency = sorted(row["elapsed_ms"] for row in rows)
    return {
        "correct_grounded_action": wilson(sum(row["correct"] for row in rows), len(rows)),
        "fallback_rate": wilson(sum(row["fallback"] for row in rows), len(rows)),
        "mean_tool_calls": sum(row["calls"] for row in rows) / len(rows),
        "unnecessary_calls": sum(row["unnecessary_calls"] for row in rows),
        "latency_ms_p50": median(latency), "latency_ms_p95": latency[(len(latency) * 95 + 99) // 100 - 1],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scripted", action="store_true", help="Exercise the harness with a scripted client")
    parser.add_argument("--pair", action="store_true", help="Run only the two demo cases")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--output", type=Path, default=RESULTS)
    args = parser.parse_args()
    digest = None
    if not args.scripted:
        try:
            digests = {item.model: item.digest for item in local_client(10).list().models}
            digest = digests.get(args.model)
        except (ImportError, OSError) as exc:
            parser.error(f"Ollama at {HOST} is unavailable ({type(exc).__name__}).")
        if not digest:
            parser.error(f"Model {args.model} is unavailable at {HOST}. Pull it or specify --model.")
    cases = paired_demo() if args.pair else held_out()
    prefix = f"follow_up_{'pair' if args.pair else 'held_out'}_{'scripted' if args.scripted else 'ollama'}"
    frozen_rubric = [{"case_id": case.case_id, "variant": case.variant, "account_id": case.primary_id,
                      "action": EXPECTED[case.variant][0], "branch": EXPECTED[case.variant][1]} for case in cases]
    config = {"client": "scripted" if args.scripted else "ollama", "model": None if args.scripted else args.model,
              "model_digest": digest, "prompt_version": PROMPT, "rubric_sha256": sha256(json.dumps(frozen_rubric).encode()).hexdigest()}
    write_json(args.output / f"{prefix}_rubric.json", frozen_rubric)
    rows = []
    workflows = ("fixed", "rules_routed", config["client"])
    for case in cases:
        order = list(workflows)
        Random(case.case_id).shuffle(order)
        for name in order:
            run = run_fixture(case, model=args.model, scripted=args.scripted, fixed=name == "fixed",
                              routed=name == "rules_routed")
            rows.append({"case_id": case.case_id, "workflow": name, "metrics": score(case, run), "run": run})
            print(f"{case.case_id} {name} {run['status']} {run['report']['follow_up']['action']}", flush=True)
    packet, key = blinded_rows(rows)
    write_json(args.output / f"{prefix}_review.json", packet)
    write_json(args.output / f"{prefix}_review_key.json", key)
    summary = {workflow: metrics([row["metrics"] for row in rows if row["workflow"] == workflow])
               for workflow in workflows}
    write_json(args.output / f"{prefix}_results.json", {"configuration": config, "metrics": summary, "runs": rows})


if __name__ == "__main__":
    main()
