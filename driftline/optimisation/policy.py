"""Versioned, deterministic approval checks for sandbox proposals."""

from fractions import Fraction


POLICY = {
    "version": 2,
    "recall_floor": 0.90,
    "max_recall_loss": 0.05,
    "min_precision_gain": 0.02,
}


def rate(numerator, denominator):
    return Fraction(numerator, denominator) if denominator else None


def assess(candidate, baseline):
    """Evaluate exact count-derived rates and return display-ready checks."""
    def recall(row):
        return rate(row["tp"], row["tp"] + row["fn"])

    def precision(row):
        return rate(row["tp"], row["tp"] + row["fp"])

    def difference(left, right):
        return left - right if left is not None and right is not None else None

    candidate_recall = recall(candidate)
    recall_loss = difference(recall(baseline), candidate_recall)
    precision_gain = difference(precision(candidate), precision(baseline))
    criteria = {
        "recall_floor": candidate_recall is not None and candidate_recall >= Fraction(str(POLICY["recall_floor"])),
        "recall_loss": recall_loss is not None and recall_loss <= Fraction(str(POLICY["max_recall_loss"])),
        "precision_gain": precision_gain is not None and precision_gain >= Fraction(str(POLICY["min_precision_gain"])),
        "workload": candidate["alerts"] < baseline["alerts"],
    }
    return {
        "passed": all(criteria.values()),
        "criteria": criteria,
        "recall_loss": None if recall_loss is None else float(recall_loss),
        "precision_gain": None if precision_gain is None else float(precision_gain),
    }


def better(candidate, baseline):
    return assess(candidate, baseline)["passed"]
