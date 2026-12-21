"""Read the frozen evaluation and regenerate the recruiter-facing v1 numbers."""

from collections import Counter
import csv
import json
from pathlib import Path

from evaluation.agent_eval import write_json

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "evaluation_archive"
RESULT = ROOT / "evaluation" / "results" / "readme_archive.json"


def main():
    summary = json.loads((ARCHIVE / "summary.json").read_text())
    detection = summary["detection"]
    modes = summary["investigations"]
    with (ARCHIVE / "manual_review.csv").open(encoding="utf-8-sig", newline="") as source:
        reviewed = list(csv.DictReader(source))
    question_counts = Counter({row["episode_id"]: row["question"] for row in reviewed}.values())
    numbers = {
        "snapshots": detection["snapshots"],
        "flagged": detection["flags"],
        "detection": detection["comparisons"],
        "question_counts": question_counts,
        "workload": json.loads((ARCHIVE / "workload_summary.json").read_text()),
        "investigations": {},
        "displayed_evidence": {key: sum(item["evidence_support"][key] for item in modes.values())
                               for key in ("numerator", "denominator")},
    }
    for mode, item in modes.items():
        rows = [row for row in reviewed if row["mode"] == mode]
        grounded = sum(len(row["grounded_checks"].split("|")) for row in rows if row["grounded_checks"])
        checks = sum(int(row["checks_suggested"] or 0) for row in rows)
        numbers["investigations"][mode] = {
            "completion": item["completion"], "facts": item["fact_coverage"],
            "evidence": item["evidence_support"], "grounded_checks": {"numerator": grounded, "denominator": checks},
            "median_ms": item["latency"]["no_model" if mode == "sql_template" else "warm"]["median_ms"],
        }
    write_json(RESULT, numbers)
    print(RESULT)


if __name__ == "__main__":
    main()
