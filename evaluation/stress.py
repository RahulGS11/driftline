"""A second, seeded detection challenge with held-out families and explicit labels."""

from collections import Counter
from datetime import timedelta
from pathlib import Path
from random import Random

from driftline.rules.v2 import THRESHOLDS
from evaluation.agent_eval import write_json
from evaluation.generate_v1 import START, SEGMENTS, Customer, Payment
from evaluation.rule_eval import Ledger, evidence, predict_episodes

SEED = 20261212
# Transaction placements are scenario assumptions. Labels encode the authored purpose.
FAMILIES = {
    "payroll": ("legitimate", "professional_services", (1, 2), (9, 14), (16000, 35000), (85, 99)),
    "marketplace_payouts": ("legitimate", "marketplace", (9, 18), (4, 12), (14000, 38000), (82, 99)),
    "seasonal_sales": ("legitimate", "seasonal_business", (9, 18), (0, 2), (15000, 44000), (10, 50)),
    "structuring_fixture": ("scripted_suspicious", "online_retail", (3, 6), (0, 3), (17000, 37000), (25, 85)),
    "fan_in_fixture": ("scripted_suspicious", "wholesale", (9, 19), (0, 4), (14000, 39000), (10, 70)),
    "pass_through_fixture": ("scripted_suspicious", "marketplace", (2, 8), (1, 4), (9000, 35000), (82, 98)),
}


def transfer_group(account, counterparties, total, cutoff, minutes, incoming):
    count = len(counterparties)
    if count == 0:
        return []
    unit, remainder = divmod(total, count)
    return [
        Payment(other if incoming else account, account if incoming else other, unit + (index == 0) * remainder,
                cutoff - timedelta(minutes=minutes[index % len(minutes)]))
        for index, other in enumerate(counterparties)
    ]


def generate(seed=SEED):
    rng = Random(seed)
    for family, parameters in FAMILIES.items():
        label, category, payer_range, payout_range, income_range, share_range = parameters
        segment = next(segment for segment in SEGMENTS if segment.key == category)
        for i in range(30):
            account = 100 + list(FAMILIES).index(family) * 30 + i
            cut = START + timedelta(days=67 + i % 10, hours=13)
            customer = Customer(account, f"Synthetic customer {account}", segment, START, [], [])
            history = [Payment(1000 + day, account, rng.randint(450, 2800) * 100, cut - timedelta(days=day))
                       for day in range(2, 32)]
            incoming_total = rng.randint(*income_range) * 100
            payout_total = incoming_total * rng.randint(*share_range) // 100
            payer_count, payout_count = rng.randint(*payer_range), rng.randint(*payout_range)
            # Some authored pass-throughs happen outside v1's scored windows.
            inbound_minutes = [79, 87, 95] if i % 3 else [45, 74, 126]
            outbound_minutes = [8, 15, 21] if i % 4 else [35, 66, 110]
            incoming = history + transfer_group(account, list(range(3000, 3000 + payer_count)), incoming_total,
                                                 cut, inbound_minutes, True)
            outgoing = transfer_group(account, list(range(4000, 4000 + payout_count)), payout_total,
                                      cut, outbound_minutes, False)
            manifest = {"episode_id": f"S{account}", "label": label, "family": family,
                        "split": "development" if i < 15 else "held_out", "assessment_at": cut.isoformat()}
            ledger = {account: (Ledger.build(incoming), Ledger.build(outgoing))}
            yield manifest, customer.segment.key, evidence(customer, ledger, cut)


def main():
    rows = list(generate())
    split = [row for row in rows if row[0]["split"] == "held_out"]
    results = {
        "seed": SEED, "synthetic": True, "splits": dict(Counter(row[0]["split"] for row in rows)),
        "manifest": [row[0] for row in rows],
        "held_out": {family: {"v1": predict_episodes(cases), "v2": predict_episodes(cases, THRESHOLDS)}
                     for family in ("all", *FAMILIES)
                     if (cases := [row for row in split if family == "all" or row[0]["family"] == family])},
    }
    write_json(Path(__file__).parent / "results" / "stress_rules.json", results)


if __name__ == "__main__":
    main()
