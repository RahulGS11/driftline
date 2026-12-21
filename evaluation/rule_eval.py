"""Regenerate the v1 cohort. Verify the v1 replay, then compare a development-selected v2."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
from random import Random

from driftline.rules.v2 import GRID, THRESHOLDS, materially_worse, triggers
from evaluation.agent_metrics import wilson
from evaluation.agent_eval import write_json
from evaluation.generate_v1 import DEFAULT_SEED, DAYS, START, add_background, build_customers, build_episodes

ROOT = Path(__file__).resolve().parents[1]
RULES = ("R1", "R2", "R3")


@dataclass
class Ledger:
    dates: list
    payments: list
    totals: list

    @classmethod
    def build(cls, transactions):
        payments = sorted(transactions, key=lambda payment: payment.at)
        totals = [0]
        for payment in payments:
            totals.append(totals[-1] + payment.cents)
        return cls([payment.at for payment in payments], payments, totals)

    def after(self, timestamp):
        return bisect_right(self.dates, timestamp)

    def sum(self, start, end):
        return Decimal(self.totals[end] - self.totals[start]) / 100


def generate():
    rng = Random(DEFAULT_SEED)
    customers, payers, recipients = build_customers(rng)
    episodes, transfers = build_episodes(customers, rng, payers, recipients)
    add_background(customers, episodes, transfers, rng)
    incoming, outgoing = defaultdict(list), defaultdict(list)
    for payment in transfers:
        incoming[payment.receiver].append(payment)
        outgoing[payment.sender].append(payment)
    ledgers = {c.id: (Ledger.build(incoming[c.id]), Ledger.build(outgoing[c.id])) for c in customers}
    return {c.id: c for c in customers}, episodes, ledgers


def evidence(customer, ledgers, at):
    """Match v1's open lower bounds and closed cutoff on the synthetic ledger."""
    incoming, outgoing = ledgers[customer.id]
    day, two_hours, one_hour, baseline_start = (at - timedelta(hours=n) for n in (24, 2, 1, 744))
    last = incoming.after(at)
    day_index, two_index, one_index = (incoming.after(t) for t in (day, two_hours, one_hour))
    base_index = incoming.after(baseline_start)
    return {
        "R1": {"incoming_sgd": incoming.sum(day_index, last),
               "baseline_total_sgd": incoming.sum(base_index, day_index)
               if max(customer.onboarded_at, START) <= baseline_start else None},
        "R2": {"incoming_sgd": incoming.sum(two_index, last),
               "distinct_payers": len({p.sender for p in incoming.payments[two_index:last]})},
        "R3": {"first_hour_incoming_sgd": incoming.sum(two_index, one_index),
               "second_hour_outgoing_sgd": outgoing.sum(outgoing.after(one_hour), outgoing.after(at))},
    }


def v1(m):
    r1, r2, r3 = (m[rule] for rule in RULES)
    return {
        "R1": v1_history(r1),
        "R2": r2["incoming_sgd"] >= 10000 and r2["distinct_payers"] >= 8,
        "R3": r3["first_hour_incoming_sgd"] >= 10000
        and r3["second_hour_outgoing_sgd"] * 5 >= r3["first_hour_incoming_sgd"] * 4,
    }


def v1_history(metrics):
    baseline = metrics["baseline_total_sgd"]
    return bool(baseline and metrics["incoming_sgd"] >= 10000 and metrics["incoming_sgd"] * 30 >= baseline * 5)


def classify(predictions):
    counts = Counter((actual, bool(predicted)) for actual, predicted in predictions)
    tp, fp, tn, fn = (counts[k] for k in ((True, True), (False, True), (False, False), (True, False)))
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": wilson(tp, tp + fp),
            "recall": wilson(tp, tp + fn), "false_positive_rate": wilson(fp, fp + tn)}


def predict_episodes(rows, thresholds=None):
    results = []
    for episode, category, snapshot in rows:
        prediction = v1(snapshot) if thresholds is None else {
            r: triggers(r, snapshot[r], category, thresholds) for r in RULES
        }
        results.append((episode["label"] == "scripted_suspicious", prediction, bool(snapshot["R1"]["baseline_total_sgd"])))
    return {key: classify((actual, any(p.values()) if key == "combined" else p[key]) for actual, p, eligible in results if key != "R1" or eligible)
            for key in (*RULES, "combined")}


def tune(rows):
    # Greedy sweep, in documented rule order. Minimize FP first among policies with the best
    # development balanced accuracy. Ties use the lower grid index. Never see held-out labels.
    selected = {r: GRID[r][0] for r in RULES}
    sweep = {}
    for r in RULES:
        candidates = []
        for point in GRID[r]:
            proposed = {**selected, r: point}
            counts = predict_episodes(rows, proposed)
            candidates.append({"threshold": point, "rule": counts[r], "combined": counts["combined"]})
        def rank(candidate):
            combined = candidate["combined"]
            return (combined["recall"]["value"] - combined["false_positive_rate"]["value"], -combined["fp"])
        selected[r] = max(candidates, key=rank)["threshold"]
        sweep[r] = candidates
    return selected, sweep


def workload(customers, ledgers, limits):
    daily = []
    interval = timedelta(minutes=30)
    for index in range(DAYS):
        start = START + timedelta(days=index)
        counts = Counter()
        case_keys = defaultdict(set)
        previous = {}
        for slot in range(48):
            at = start + slot * interval
            for customer in customers.values():
                if at < customer.onboarded_at:
                    continue
                snapshot = evidence(customer, ledgers, at)
                old = v1(snapshot)
                for rule in RULES:
                    if old[rule]:
                        counts["v1"] += 1
                        case_keys["v1"].add(customer.id)
                    metrics = snapshot[rule]
                    key = customer.id, rule
                    if triggers(rule, metrics, customer.segment.key, limits):
                        counts["v2_raw"] += 1
                        case_keys["v2_raw"].add(customer.id)
                        if materially_worse(rule, metrics, previous.get(key)):
                            counts["v2"] += 1
                            case_keys["v2"].add(customer.id)
                            previous[key] = metrics
        daily.append({"day": start.date().isoformat(), "alerts": {k: counts[k] for k in ("v1", "v2_raw", "v2")},
                      "cases": {k: len(case_keys[k]) for k in ("v1", "v2_raw", "v2")}})
    totals = {}
    for k in ("v1", "v2_raw", "v2"):
        alerts, cases = (sum(day[field][k] for day in daily) for field in ("alerts", "cases"))
        totals[k] = {"alerts": alerts, "cases": cases, "alerts_per_case": alerts / cases if cases else None,
                     "alerts_per_day": alerts / len(daily)}
    return {"days": len(daily), "totals": totals, "daily": daily}


def svg_chart(sweep):
    """Precise scatterplot drawn from the CSV-equivalent sweep values."""
    items = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 590 270" role="img" aria-labelledby="title">',
             '<title id="title">Development precision and recall by individual rule threshold</title>',
             '<rect width="590" height="270" fill="#0b1b33"/>',
             '<text x="15" y="22" fill="#f7f8fa" font-family="sans-serif">Development precision / recall</text>']
    for i, (rule, points) in enumerate(sweep.items()):
        x = 36 + 188 * i
        items.extend([
            f'<path d="M{x} 54V204h140" fill="none" stroke="#a5bfff"/>',
            f'<text x="{x}" y="46" fill="white">{rule}</text>',
            f'<text x="{x}" y="224" fill="white" font-size="12">0</text>',
            f'<text x="{x + 125}" y="224" fill="white" font-size="12">100%</text>',
        ])
        for point in points:
            p, r = (point["rule"][k]["value"] for k in ("precision", "recall"))
            if p is None or r is None:
                continue
            items.append(f'<circle cx="{x + r * 140:.2f}" cy="{204 - p * 150:.2f}" r="4" fill="#5b8cff">'
                         f'<title>{rule} {point["threshold"]}: precision {p:.1%}, recall {r:.1%}</title></circle>')
    items.extend(['<text x="36" y="250" fill="#f7f8fa" font-family="sans-serif" font-size="12">'
                  'Recall → · Precision ↑ · Undefined points omitted</text>', '</svg>'])
    return "\n".join(items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "results")
    parser.add_argument("--development-only", action="store_true")
    args = parser.parse_args()
    customers, episodes, ledgers = generate()
    cohorts = defaultdict(list)
    for episode in episodes:
        customer = customers[episode["customer_id"]]
        snapshot = evidence(customer, ledgers, datetime.fromisoformat(episode["assessment_at"]))
        cohorts[episode["split"]].append((episode, customer.segment.key, snapshot))
    selected, sweep = tune(cohorts["development"])
    if args.development_only:
        print(selected)
        return
    if selected != THRESHOLDS:
        raise SystemExit(f"Frozen v2 thresholds do not match the development sweep: {selected}")
    archive = json.loads((ROOT / "evaluation_archive/summary.json").read_text())["detection"]["comparisons"]
    old = predict_episodes(cohorts["held_out"])
    for rule, counts in old.items():
        assert all(counts[k] == archive[rule][k] for k in ("tp", "fp", "tn", "fn")), (rule, counts)
    loads = workload(customers, ledgers, selected)
    old_work = json.loads((ROOT / "evaluation_archive/workload_summary.json").read_text())
    assert (loads["totals"]["v1"]["alerts"], loads["totals"]["v1"]["cases"]) == (
        old_work["alerts"], old_work["customer_day_cases"])
    r3_misses = [{"episode_id": episode["episode_id"], "scenario": episode["family"],
                  "first_hour_incoming_sgd": float(snapshot["R3"]["first_hour_incoming_sgd"]),
                  "second_hour_outgoing_sgd": float(snapshot["R3"]["second_hour_outgoing_sgd"])}
                 for episode, _, snapshot in cohorts["held_out"] if episode["label"] == "scripted_suspicious"]
    write_json(args.output / "rules_comparison.json", {"seed": DEFAULT_SEED, "thresholds": selected, "sweep": sweep,
               "held_out": {"v1": old, "v2": predict_episodes(cohorts["held_out"], selected)},
               "workload": loads, "v1_r3_scripted_positives": r3_misses})
    (args.output / "rule_tradeoff.svg").write_text(svg_chart(sweep), encoding="utf-8")
    print(json.dumps({"thresholds": selected, "workload": loads["totals"]}, indent=2))


if __name__ == "__main__":
    main()
