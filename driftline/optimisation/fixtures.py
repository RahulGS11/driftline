"""Separate labelled cohorts. Detection runs on ledger features before labels are joined."""

from dataclasses import dataclass
from random import Random


DAY = 86_400
WINDOW = 1_800
SPLITS = ("Development", "Validation", "Held out")
SEEDS = {"Development": 704, "Validation": 841, "Held out": 946}


@dataclass(frozen=True)
class Case:
    account_id: int
    window_id: int
    segment: str
    positive: bool

    @property
    def key(self):
        return self.account_id, self.window_id


@dataclass(frozen=True)
class Dataset:
    cases: list[Case]
    anchors: list[dict]
    ledger: list[dict]


def generate(rule_id: str, split: str) -> Dataset:
    rng = Random(SEEDS[split])
    start = SPLITS.index(split) * 60 * DAY // WINDOW
    cases, anchors, ledger = [], [], []

    def add(account, timestamp, cents, direction):
        ledger.append(dict(account_id=account, event_second=timestamp,
                           amount_cents=cents, direction=direction))

    for i in range(360):
        draw = rng.random()
        positive = draw < 0.20
        resembling = 0.20 <= draw < 0.55
        if rule_id == "R001":
            account = i % 24 + 1
            window = start + 4 * (i // 24)
            if positive:
                low, high = (11, 25) if split == "Held out" else (12, 26)
                count, duration = rng.randint(low, high), rng.randint(180, 1000)
            elif resembling:
                count, duration = rng.randint(9, 18), rng.randint(420, 1250)
            else:
                count, duration = rng.randint(2, 9), rng.randint(700, 1200)
            segment = "Merchant" if resembling else "Retail"
            timestamp = window * WINDOW + rng.randint(0, 300)
            for offset in sorted(rng.sample(range(duration), count)):
                add(account, timestamp + offset, 5_000, "out")

        elif rule_id == "R002":
            account, window = i + 1, start + 2 * i
            timestamp = window * WINDOW + 60
            amount = rng.randint(100_000, 900_000)
            add(account, timestamp, amount, "in")
            if positive:
                percent = rng.randint(70 if split == "Held out" else 78, 102)
                duration = rng.randint(1000, 4250)
            elif resembling:
                percent, duration = rng.randint(54, 98), rng.randint(1800, 5400)
            else:
                percent, duration = rng.randint(6, 58), rng.randint(2400, 6800)
            segment = "Supplier settlement" if resembling else "Retail"
            payout_count = rng.randint(2, 4)
            for offset in sorted(rng.sample(range(300, duration), payout_count)):
                add(account, timestamp + offset, amount * percent // (100 * payout_count), "out")

        else:
            account, window = i + 1, start + 2 * i
            timestamp = window * WINDOW + 60
            typical_amount = rng.randint(3_000, 80_000)
            segment = "Seasonal business" if resembling else "Retail"
            reference_days = rng.sample(range(1, 30), rng.randint(12, 25))
            for days in sorted(reference_days):
                add(account, timestamp - days * DAY, typical_amount * rng.randint(75, 125) // 100, "out")
            if positive:
                multiplier_tenths = rng.randint(32 if split == "Held out" else 36, 70)
            elif resembling:
                multiplier_tenths = rng.randint(24, 52)
            else:
                multiplier_tenths = rng.randint(8, 26)
            add(account, timestamp, typical_amount * multiplier_tenths // 10, "out")

        cases.append(Case(account, window, segment, positive))
        anchors.append(dict(account_id=account, window_id=window, event_second=timestamp))
    return Dataset(cases, anchors, ledger)
