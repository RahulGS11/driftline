"""Seeded synthetic evidence fixtures. Plans and reference facts are defined before model runs."""

from dataclasses import dataclass
from datetime import datetime
from random import Random

from driftline.investigation.tools import CaseTools, envelope

SEED = 20261211
CUTOFF = datetime.fromisoformat("2026-11-06T12:00:00+08:00")
HISTORY = ("compare_historical_activity", {})
PROFILE = ("get_customer_profile", {})
FLOW = ("analyse_fund_movements", {})
OUTGOING = ("get_transaction_history", {"direction": "outgoing"})
ABSENCE = ("get_counterparty_history", {})


def recipient(account_id):
    return ("get_counterparty_history", {"account_id": account_id})


@dataclass
class Scenario:
    case_id: int
    kind: str
    variant: str
    question: str
    snapshot: dict
    baseline: dict
    movement: dict
    outgoing: list
    required: list
    facts: list
    ordered: list
    target: int | None


class FixtureTools(CaseTools):
    """Real tool argument validation with synthetic snapshots and query responses."""

    def __init__(self, scenario):
        super().__init__(None, scenario.snapshot, CUTOFF, case_id=scenario.case_id)
        self.scenario = scenario

    def rule_evidence(self, rule_id):
        if rule_id == "R1":
            return envelope(self.report, "HISTORY", self.scenario.baseline)
        return envelope(self.report, "MOVEMENT", self.scenario.movement)

    def transaction_history(self, direction):
        rows = [] if direction == "incoming" else self.scenario.outgoing
        incoming = self.report["payment_facts"]["incoming_sgd"]
        total = sum(row["amount"] for row in rows)
        if direction != "outgoing":
            total += incoming
        return envelope(self.report, f"TX-{direction.upper()}", {
            "payment_direction": direction, "observed_payment_count": len(rows) + int(direction != "outgoing"),
            "observed_payment_total_sgd": total,
        }, {"preview": rows})


def scenarios(seed=SEED):
    rng = Random(seed)
    case_id = 0
    for kind in ("baseline", "movement", "recipients", "multi_step"):
        for index in range(15):
            case_id += 1
            income = rng.randint(192, 460) * 100
            prior = rng.randint(0, 12)
            baseline_amount = rng.randint(300, 1400)
            target = rng.sample(range(1000, 9999), 2)
            # Account order is independent of transaction recency.
            most_recent, older = target
            has_payout = kind == "multi_step" or (kind in {"movement", "recipients"} and index % 3 != 0)
            gap = kind == "baseline" and index % 3 == 1
            explained = kind == "baseline" and index % 3 == 2
            outgoing_total = income * rng.choice((70, 85, 90)) // 100 if has_payout else 0
            category = ("seasonal wholesale" if explained else rng.choice(("marketplace", "payroll services", "retail")))
            outgoing = []
            if has_payout:
                outgoing = [
                    {"receiver_account_id": most_recent, "amount": outgoing_total * 3 // 4},
                    {"receiver_account_id": older, "amount": outgoing_total - outgoing_total * 3 // 4},
                ]
            recipient_rows = sorted([
                {"account_id": account, "observed_prior_payments": prior if account == most_recent else 1,
                 "observed_prior_total_sgd": (prior if account == most_recent else 1) * 500}
                for account in target if has_payout
            ], key=lambda row: row["account_id"])
            snapshot = {
                "case_id": case_id, "as_of": CUTOFF.isoformat(),
                "customer": {"business_category": category, "description": "Synthetic customer profile",
                             "observed_from": "2026-11-01" if gap else "2026-09-01"},
                "payment_facts": {"incoming_sgd": income, "outgoing_sgd": outgoing_total},
                "recipient_history": {"preview": recipient_rows, "recipient_count": len(recipient_rows),
                                      "full_window_observed": not gap, "start_exclusive": "2026-10-06",
                                      "end_inclusive": "2026-11-05"},
            }
            baseline = {"incoming_sgd": income, "baseline_average_daily_sgd": None if gap else baseline_amount,
                        "baseline_available": not gap, "baseline_status": "insufficient_history" if gap else "available"}
            movement = {"first_hour_incoming_sgd": income, "second_hour_outgoing_sgd": outgoing_total,
                        "outgoing_share_percent": round(outgoing_total * 100 / income, 2),
                        "rule_status": "triggered" if outgoing_total * 5 >= income * 4 else "clear"}
            ordered, discovery_target = [], None
            question = kind
            if kind == "baseline":
                variant = "coverage_gap" if gap else "profile_context" if explained else "baseline"
                question = "spike_context" if explained else kind
                field = "baseline_status" if gap else "baseline_average_daily_sgd"
                required = [HISTORY] + ([PROFILE] if explained else [])
                facts = [("PAYMENTS", "incoming_sgd", income), ("HISTORY", field, baseline[field])]
                if explained:
                    facts.append(("PROFILE", "business_category", category))
            elif kind == "movement":
                variant = "decoy_recipient" if has_payout else "no_payout"
                required = [FLOW]
                facts = [("MOVEMENT", field, movement[field]) for field in
                         ("first_hour_incoming_sgd", "second_hour_outgoing_sgd")]
            elif kind == "recipients":
                variant = "two_recipients" if has_payout else "no_recipient"
                required = [OUTGOING, *(recipient(account) for account in sorted(target))] if has_payout else [
                    OUTGOING, ABSENCE]
                ordered = [(OUTGOING, call) for call in required[1:]]
                facts = [(f"RECIPIENT-{row['account_id']}", "recipient_1_prior_payments", row["observed_prior_payments"])
                         for row in recipient_rows] if has_payout else [("RECIPIENTS", "linked_recipient_count", 0)]
                discovery_target = most_recent if has_payout else None
            else:
                variant = "follow_latest_payout"
                required = [FLOW, OUTGOING, recipient(most_recent)]
                ordered = [(FLOW, OUTGOING), (OUTGOING, recipient(most_recent))]
                facts = [("MOVEMENT", "first_hour_incoming_sgd", income),
                         ("MOVEMENT", "second_hour_outgoing_sgd", outgoing_total),
                         ("TX-OUTGOING", "observed_payment_count", 2),
                         (f"RECIPIENT-{most_recent}", "recipient_1_prior_payments", prior)]
                discovery_target = most_recent
            yield Scenario(case_id, kind, variant, question, snapshot, baseline, movement, outgoing, required,
                           facts, ordered, discovery_target)
