"""Fixed-seed transaction export for trying the complete upload workflow."""

import csv
from datetime import datetime, timedelta, timezone
from io import StringIO
from random import Random


def demo_csv():
    rng = Random(6122026)
    start = datetime(2026, 8, 1, tzinfo=timezone.utc)
    accounts = [f"AC-{i:04d}" for i in range(1, 1001)]
    segments = dict(zip(accounts, (("Retail", "Merchant", "Small business", "Marketplace") * 250)))
    rows = []

    def add(at, sender, receiver, amount):
        rows.append((at, sender, receiver, amount, segments[sender]))

    for i, account in enumerate(accounts):
        hour = int(i / (len(accounts) - 1) * (90 * 24 - 1))
        add(start + timedelta(hours=hour), account, accounts[(i + 93) % len(accounts)], rng.randint(500, 48_000))
    for index in range(42):
        subject = accounts[index * 4]
        at = start + timedelta(days=31 + index, hours=6)
        for offset in range(14 + index % 6):
            add(at + timedelta(seconds=26 * offset), subject, rng.choice(accounts[500:]), rng.randint(1500, 36000))
    for index in range(25):
        subject = accounts[100 + index]
        at = start + timedelta(days=40 + index, hours=10)
        add(at, rng.choice(accounts[500:]), subject, 490_000 + index * 2_000)
        add(at + timedelta(minutes=12), subject, rng.choice(accounts[500:]), 240_000)
        add(at + timedelta(minutes=34), subject, rng.choice(accounts[500:]), 220_000)
    for index in range(24):
        subject = accounts[330 + index]
        at = start + timedelta(days=61 + index, hours=8)
        for days in range(1, 12):
            add(at - timedelta(days=days), subject, rng.choice(accounts[500:]), rng.randint(10_000, 32_000))
        add(at, subject, rng.choice(accounts[500:]), rng.randint(275_000, 660_000))
    for index in range(len(rows), 10_000):
        offset = rng.randrange(90 * 86_400)
        sender = accounts[index % 1000]
        receiver = rng.choice(accounts)
        if sender == receiver:
            receiver = accounts[(index + 1) % 1000]
        add(start + timedelta(seconds=offset), sender, receiver, rng.randint(1000, 100_000))
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["transaction_id", "timestamp", "from_account", "to_account", "amount", "currency", "segment"])
    for index, (at, sender, receiver, cents, segment) in enumerate(sorted(rows), 1):
        writer.writerow([f"DL-{index:06d}", at.isoformat(), sender, receiver,
                         f"{cents // 100}.{cents % 100:02d}", "SGD", segment])
    return output.getvalue().encode("utf-8")


TEMPLATE = b"""transaction_id,timestamp,from_account,to_account,amount,currency,segment
EX-00001,2026-08-01T09:00:00+08:00,merchant-101,customer-021,129.50,SGD,Merchant
EX-00002,2026-08-01T09:15:00+08:00,customer-021,supplier-314,75.00,SGD,Retail
"""
