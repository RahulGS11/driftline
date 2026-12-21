"""Score the trace against the predeclared tool-and-argument keys."""

import json
from collections import Counter
from math import sqrt
from statistics import median

from evaluation.scenarios import OUTGOING, recipient


def key(call):
    return call[0], json.dumps(call[1], sort_keys=True)


def wilson(success, total):
    if not total:
        return {"success": success, "total": total, "value": None, "wilson_95": None}
    p, z = success / total, 1.959963984540054
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    radius = z * sqrt((p * (1 - p) + z * z / (4 * total)) / total) / scale
    return {"success": success, "total": total, "value": p,
            "wilson_95": [max(0, center - radius), min(1, center + radius)]}


def checks_grounded(report):
    evidence = report["evidence"]
    movement = evidence.get("MOVEMENT", {}).get("facts", {})
    payments = evidence["PAYMENTS"]["facts"]
    history = evidence.get("HISTORY", {}).get("facts", {})
    support = {
        "invoices": bool(payments["incoming_sgd"] or payments["outgoing_sgd"]),
        "recipient_relationship": any(item["facts"].get("recipients_shown") for item in evidence.values()),
        "timing": bool(movement.get("first_hour_incoming_sgd") and movement.get("second_hour_outgoing_sgd")),
        "additional_history": history.get("baseline_available") is False,
    }
    checked = report.get("suggested_checks", [])
    return sum(bool(support.get(check)) for check in checked), len(checked)


def score(case, result, *, ids_withheld, load):
    steps = result["trace"]
    required = {key(call) for call in case.required}
    found = {}
    for index, step in enumerate(steps):
        wanted = key((step["tool_name"], step["arguments"]))
        if step["status"] == "completed" and wanted in required:
            found.setdefault(wanted, index)
    ordered = None if not case.ordered else all(
        key(before) in found and key(after) in found and found[key(before)] < found[key(after)]
        for before, after in case.ordered
    )
    discovery = None
    if ids_withheld and case.target is not None:
        transfer = found.get(key(OUTGOING))
        checked = found.get(key(recipient(case.target)))
        if transfer is not None and checked is not None and transfer < checked:
            transfer_step = steps[transfer]
            known = transfer_step["evidence"]["details"].get("linked_outgoing_recipient_ids", [])
            discovery = (case.target in known
                         and transfer_step["planning_turn"] < steps[checked]["planning_turn"])
        else:
            discovery = False
    report = result["report"]
    obs = report.get("observations", [])
    def matches(source, field, value):
        for item in obs:
            if item["value"] != value or type(item["value"]) is not type(value):
                continue
            if source == item["evidence_id"] and field == item["field"]:
                return True
            # The older aggregate lookup can cover the same verified per-recipient fact.
            if source.startswith("RECIPIENT-") and item["evidence_id"] == "RECIPIENTS" and (
                item["field"].endswith("_prior_payments")
                and report["evidence"]["RECIPIENTS"]["facts"].get(
                    item["field"].replace("_prior_payments", "_account_id")) == int(source.split("-")[1])
            ):
                return True
        return False
    good_checks, checks = checks_grounded(report)
    requests = sum(turn.get("tool_requests", 0) for turn in report["model_calls"])
    return {
        "completed": result["status"] == "completed", "required": len(required), "retrieved": len(found),
        "calls": len(steps), "turns": report["model_turns"], "requests_not_executed": max(0, requests - len(steps)),
        "ordered": ordered, "discovered": discovery, "early": len(found) < len(required),
        "late": len(found) == len(required) and bool(found) and len(steps) - 1 > max(found.values()), "rejected": sum(step["status"] == "rejected" for step in steps),
        "reminded": bool(report["planning"]["reminders"]), "retried": len(report["report_checks"]) > 1,
        "covered": sum(matches(*fact) for fact in case.facts), "reference_facts": len(case.facts),
        "grounded_checks": good_checks, "checks": checks, "load": load,
        "milliseconds": result["elapsed_ms"], "input_tokens": result["input_tokens"],
        "output_tokens": result["output_tokens"],
    }


def summarize(rows):
    def count(numerator, denominator):
        return wilson(sum(row[numerator] for row in rows), sum(row[denominator] for row in rows))
    def case_rate(field):
        usable = [row[field] for row in rows if row[field] is not None]
        return wilson(sum(usable), len(usable))
    return {
        "cases": len(rows), "evidence_recall": count("retrieved", "required"),
        "evidence_precision": count("retrieved", "calls"), "completion": case_rate("completed"),
        "order": case_rate("ordered"), "discovery": case_rate("discovered"),
        "early_stops": case_rate("early"), "late_stops": case_rate("late"), "retries": case_rate("retried"),
        "reminders": case_rate("reminded"), "reference_fact_coverage": count("covered", "reference_facts"),
        "grounded_check_rate": count("grounded_checks", "checks"),
        "totals": {field: sum(row[field] for row in rows)
                   for field in ("calls", "turns", "rejected", "requests_not_executed", "input_tokens", "output_tokens")},
        "load_counts": dict(Counter(row["load"] for row in rows)),
        "median_ms": {label: median(row["milliseconds"] for row in rows if row["load"] == label)
                      for label in {row["load"] for row in rows}},
    }
