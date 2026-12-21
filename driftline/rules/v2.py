"""Experimental v2 thresholds and material-change suppression."""

from decimal import Decimal
from typing import Any, Mapping


# Daily amounts and payer counts are simulator assumptions, not industry benchmarks.
CONTEXT = {
    "online_retail": (3200, 4),
    "wholesale": (10800, 3),
    "professional_services": (10800, 2),
    "seasonal_business": (5200, 4),
    "marketplace": (4800, 8),
}
GRID = {
    "R1": [(amount, multiple) for amount in (10_000, 20_000, 30_000, 40_000) for multiple in (2, 3, 4)],
    "R2": [(amount, payers) for amount in (10_000, 20_000, 30_000) for payers in (8, 12, 16)],
    "R3": [(amount, ratio) for amount in (5_000, 10_000, 15_000) for ratio in (60, 80, 90)],
}
# Filled from the development-only sweep. Held-out outcomes do not select these values.
THRESHOLDS = {"R1": (20_000, 2), "R2": (10_000, 8), "R3": (5_000, 90)}
MATERIAL_CHANGE = Decimal("1.25")


def triggers(rule: str, metrics: Mapping[str, Any], category: str,
             thresholds: Mapping[str, tuple[int, int]] = THRESHOLDS) -> bool:
    amount, context = thresholds[rule]
    expected_volume, expected_payers = CONTEXT.get(category, (0, 0))
    if rule == "R1":
        observed = metrics["baseline_total_sgd"]
        return bool(observed and metrics["incoming_sgd"] >= max(amount, expected_volume * context)
                    and metrics["incoming_sgd"] * 30 >= observed * 5)
    if rule == "R2":
        return bool(metrics["incoming_sgd"] >= amount
                    and metrics["distinct_payers"] >= max(context, expected_payers + 1))
    incoming = metrics["first_hour_incoming_sgd"]
    return bool(incoming >= amount and metrics["second_hour_outgoing_sgd"] * 100 >= incoming * context)


def materially_worse(rule: str, current: Mapping[str, Any], previous: Mapping[str, Any] | None) -> bool:
    """Compare against the last emitted alert for this rule and customer-day."""
    if previous is None:
        return True
    keys = {
        "R1": ("incoming_sgd",), "R2": ("incoming_sgd", "distinct_payers"),
        "R3": ("first_hour_incoming_sgd", "second_hour_outgoing_sgd"),
    }[rule]
    return any(current[k] > previous[k] and Decimal(str(current[k])) >= Decimal(str(previous[k])) * MATERIAL_CHANGE
               for k in keys)
