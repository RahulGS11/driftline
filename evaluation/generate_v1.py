"""Generate driftline's synthetic payment data and separate evaluation labels."""

import argparse
import csv
import json
import random
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


DEFAULT_SEED = 20261211
START = datetime(2026, 9, 1, tzinfo=timezone(timedelta(hours=8)))
DAYS = 90
EXTERNAL_ACCOUNTS = 120


@dataclass(frozen=True)
class Segment:
    key: str
    description: str
    count: int
    active_probability: float
    receipts: tuple[int, int]
    payouts: tuple[int, int]
    receipt_sgd: tuple[int, int]
    payout_sgd: tuple[int, int]


SEGMENTS = (
    Segment("online_retail", "Online retailer handling customer orders.", 60, .78,
            (2, 4), (0, 2), (30, 800), (200, 1900)),
    Segment("wholesale", "Wholesaler settling supplier invoices.", 50, .72,
            (1, 3), (1, 2), (400, 3600), (300, 3900)),
    Segment("professional_services", "Firm receiving project and service fees.", 40, .59,
            (1, 2), (0, 2), (150, 5400), (100, 2200)),
    Segment("seasonal_business", "Merchant with seasonal demand and event orders.", 30, .52,
            (1, 4), (0, 2), (100, 1300), (150, 2600)),
    Segment("marketplace", "Marketplace collecting buyer payments and settling merchants.", 20, .84,
            (4, 8), (0, 3), (40, 600), (200, 2300)),
)


@dataclass
class Customer:
    id: int
    name: str
    segment: Segment
    onboarded_at: datetime
    payers: list[int]
    recipients: list[int]


@dataclass(frozen=True)
class Payment:
    sender: int
    receiver: int
    cents: int
    at: datetime


def build_customers(rng):
    external_start = sum(segment.count for segment in SEGMENTS) + 1
    payer_pool = list(range(external_start, external_start + 60))
    recipient_pool = list(range(external_start + 60, external_start + EXTERNAL_ACCOUNTS))
    customers = []
    names = {
        "wholesale": ("Meridian Office Supplies", "Cedar Trading"),
        "professional_services": ("Northstar Design Studio",),
        "marketplace": ("Harbour Market",),
    }
    for segment in SEGMENTS:
        for number in range(segment.count):
            named = names.get(segment.key, ())
            default_name = f"Synthetic {segment.key.replace('_', ' ').title()} {number + 1:02d}"
            name = named[number] if number < len(named) else default_name
            customers.append(Customer(
                id=len(customers) + 1,
                name=name,
                segment=segment,
                onboarded_at=START - timedelta(days=rng.randint(15, 400)),
                payers=rng.sample(payer_pool, 14),
                recipients=rng.sample(recipient_pool, 8),
            ))
    return customers, payer_pool, recipient_pool


def episode_payments(customer, family, label, cutoff, rng, payer_pool, recipient_pool):
    if family == "meridian_worked_example":
        receipts = [
            Payment(payer, customer.id, 1_200_000, cutoff - timedelta(minutes=115 - i * 6))
            for i, payer in enumerate(customer.payers[:10])
        ]
        payouts = [
            Payment(customer.id, customer.recipients[0], 6_000_000, cutoff - timedelta(minutes=30)),
            Payment(customer.id, customer.recipients[1], 4_800_000, cutoff),
        ]
        return receipts + payouts

    # Families describe observed payment shapes. Both labels can share a shape.
    if family == "project_or_bulk_receipt":
        receipt_count = rng.randint(1, 4)
        receipt_range = (1800, 12_000)
        payout_count = rng.randint(0, 2)
    elif family == "collection_batch":
        receipt_count = rng.randint(4, 15)
        receipt_range = (550, 3300)
        payout_count = rng.randint(0, 2)
    else:
        receipt_count = rng.randint(3, 13)
        receipt_range = (700, 4600)
        payout_count = rng.randint(1, 4)

    # Both classes contain bursts and new counterparties. Scripted review
    # episodes are more likely to include these traits. The draws use no
    # monitoring-rule thresholds.
    scripted_suspicious = label == "scripted_suspicious"
    burst_probability = .70 if scripted_suspicious else .24
    wider_pool_probability = .45 if scripted_suspicious else .22
    burst = rng.random() < burst_probability
    amount_percent = rng.randint(135, 240) if burst else rng.randint(75, 135)
    first_receipt_minute = 125 if burst else 155
    source_payers = payer_pool if rng.random() < wider_pool_probability else customer.payers
    payers = rng.sample(source_payers, min(receipt_count, len(source_payers)))
    receipts = [
        Payment(rng.choice(payers) if i >= len(payers) else payers[i], customer.id,
                rng.randint(*receipt_range) * amount_percent,
                cutoff - timedelta(minutes=rng.randint(65, first_receipt_minute)))
        for i in range(receipt_count)
    ]
    payout_pool = recipient_pool if rng.random() < wider_pool_probability else customer.recipients
    payouts = [
        Payment(customer.id, rng.choice(payout_pool), rng.randint(65_000, 850_000),
                cutoff - timedelta(minutes=rng.randint(0, 56)))
        for _ in range(payout_count)
    ]
    return receipts + payouts


def build_episodes(customers, rng, payer_pool, recipient_pool):
    episodes = []
    payments = []
    for segment in SEGMENTS:
        group = [customer for customer in customers if customer.segment == segment]
        fixed = {
            "wholesale": "Meridian Office Supplies",
            "professional_services": "Northstar Design Studio",
        }.get(segment.key)
        if fixed:
            reserved = next(customer for customer in group if customer.name == fixed)
            choices = [reserved, *rng.sample([c for c in group if c != reserved], 7)]
        else:
            choices = rng.sample(group, 8)

        for index, customer in enumerate(choices):
            split = "development" if index < 4 else "held_out"
            label = "legitimate" if index % 4 < 2 else "scripted_suspicious"
            day = rng.randint(60, 74) if split == "development" else rng.randint(75, 89)
            cutoff = START + timedelta(days=day, hours=rng.choice((11, 14, 16, 19)))
            family = rng.choice(("project_or_bulk_receipt", "collection_batch", "receipts_then_payouts"))
            if customer.name == "Meridian Office Supplies":
                cutoff = START + timedelta(days=day, hours=11)
                family = "meridian_worked_example"
            if customer.name == "Northstar Design Studio" or index in (3, 7):
                days_observed = 9 if customer.name == "Northstar Design Studio" else rng.randint(5, 18)
                customer.onboarded_at = cutoff - timedelta(days=days_observed)

            transfers = episode_payments(customer, family, label, cutoff, rng, payer_pool, recipient_pool)
            first_index = len(payments)
            payments.extend(transfers)
            explanation = (
                "Simulated customer receipts or supplier settlement with a legitimate commercial explanation."
                if label == "legitimate"
                else "Simulated escalation fixture with payment features for contextual review."
            )
            episodes.append({
                "episode_id": f"E{len(episodes) + 1:03}",
                "split": split,
                "label": label,
                "family": family,
                "customer_id": customer.id,
                "assessment_at": cutoff.isoformat(),
                "explanation": explanation,
                "payment_indices": list(range(first_index, len(payments))),
            })
    return episodes, payments


def add_background(customers, episodes, payments, rng):
    # Reserve a full day before each scored cutoff to isolate the scripted event.
    windows_by_customer = {}
    for episode in episodes:
        cutoff = datetime.fromisoformat(episode["assessment_at"])
        windows_by_customer[episode["customer_id"]] = (cutoff - timedelta(days=1), cutoff)

    def available(customer, timestamp):
        window = windows_by_customer.get(customer.id)
        return timestamp >= customer.onboarded_at and (
            window is None or not (window[0] < timestamp <= window[1])
        )

    for day in range(DAYS):
        midnight = START + timedelta(days=day)
        for customer in customers:
            segment = customer.segment
            active_probability = segment.active_probability
            if segment.key == "seasonal_business" and day % 30 in (4, 5, 6, 24, 25):
                active_probability = .85
            if rng.random() >= active_probability:
                continue

            for _ in range(rng.randint(*segment.receipts)):
                timestamp = midnight + timedelta(minutes=rng.randint(8 * 60, 21 * 60))
                if available(customer, timestamp):
                    low, high = segment.receipt_sgd
                    payments.append(Payment(rng.choice(customer.payers), customer.id,
                                            rng.randint(low * 100, high * 100), timestamp))
            for _ in range(rng.randint(*segment.payouts)):
                timestamp = midnight + timedelta(minutes=rng.randint(8 * 60, 21 * 60))
                if available(customer, timestamp):
                    low, high = segment.payout_sgd
                    payments.append(Payment(customer.id, rng.choice(customer.recipients),
                                            rng.randint(low * 100, high * 100), timestamp))

        # An internal payment is one transfer, visible from both customer accounts.
        for _ in range(3):
            sender, receiver = rng.sample(customers, 2)
            timestamp = midnight + timedelta(minutes=rng.randint(9 * 60, 17 * 60))
            if available(sender, timestamp) and available(receiver, timestamp):
                payments.append(Payment(sender.id, receiver.id, rng.randint(8_000, 260_000), timestamp))


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def write_dataset(root, seed):
    rng = random.Random(seed)
    customers, payer_pool, recipient_pool = build_customers(rng)
    episodes, payments = build_episodes(customers, rng, payer_pool, recipient_pool)
    add_background(customers, episodes, payments, rng)

    data = root / "data" / "driftline_seed"
    evaluation = root / "evaluation" / "driftline_seed"
    data.mkdir(parents=True, exist_ok=True)
    evaluation.mkdir(parents=True, exist_ok=True)

    write_csv(data / "customers.csv",
              ("customer_id", "name", "business_category", "description", "onboarded_at"),
              ((c.id, c.name, c.segment.key, c.segment.description, c.onboarded_at.isoformat())
               for c in customers))

    accounts = [(c.id, c.id, c.name + " operating account", "monitored") for c in customers]
    accounts += [(i, None, f"Synthetic external account {i}", "external")
                 for i in [*payer_pool, *recipient_pool]]
    write_csv(data / "accounts.csv", ("account_id", "customer_id", "display_name", "account_kind"),
              accounts)

    # Chronological IDs mix background and scripted transfers in the same series.
    ordered_indices = sorted(range(len(payments)), key=lambda index: payments[index].at)
    transaction_ids = {index: number for number, index in enumerate(ordered_indices, start=1)}

    def transaction_rows():
        for index in ordered_indices:
            payment = payments[index]
            dollars, cents = divmod(payment.cents, 100)
            yield (transaction_ids[index], payment.sender, payment.receiver,
                   f"{dollars}.{cents:02d}", "SGD", payment.at.isoformat())

    write_csv(data / "transactions.csv",
              ("transaction_id", "sender_account_id", "receiver_account_id", "amount", "currency",
               "occurred_at"), transaction_rows())

    for episode in episodes:
        episode["transaction_ids"] = [transaction_ids[i] for i in episode.pop("payment_indices")]
    for split in ("development", "held_out"):
        selected = [episode for episode in episodes if episode["split"] == split]
        manifest = {"generator_version": 1, "seed": seed, "window_start": START.isoformat(),
                    "window_end_exclusive": (START + timedelta(days=DAYS)).isoformat(),
                    "episodes": selected}
        with (evaluation / f"{split}.json").open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(manifest, stream, indent=2)
            stream.write("\n")
        print(f"{split}: {len(selected)} episodes ({dict(Counter(e['label'] for e in selected))})")
    print(f"Seed {seed} | {len(customers):,} customers | {len(accounts):,} accounts | "
          f"{len(payments):,} transactions")
    print("Load only the three CSV files under data/driftline_seed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()
    write_dataset(Path(__file__).resolve().parent, args.seed)


if __name__ == "__main__":
    main()
