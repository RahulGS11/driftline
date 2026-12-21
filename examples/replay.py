"""Replay the synthetic Finchmere example in memory, without a server or model."""

from pathlib import Path

from sqlalchemy import create_engine

from driftline.optimisation import store
from driftline.optimisation.backtest import RULES
from driftline.optimisation.investigate import run_investigation
from driftline.web import imports, monitor


STATEMENT = Path(__file__).with_name("Finchmere_Freight.csv")
OPTIONS = {
    "layout": "statement",
    "date_format": "DD/MM/YYYY",
    "zone": "Singapore time (UTC+08:00)",
    "mapping": {
        "payment_id": "Booking Ref",
        "account": "Statement Account",
        "counterparty": "Counterparty Name",
        "occurred_at": "Effective On (SGT)",
        "amount": "Net Movement",
        "currency": "CCY",
        "status": "Settlement State",
        "segment": "Business Line",
    },
}


def replay(engine):
    """Use the same import, scan, scoring and approval policy as the workspace."""
    monitor.initialise(engine)
    rows, preview = imports.normalise(STATEMENT.name, STATEMENT.read_bytes(), OPTIONS)
    result = monitor.import_dataset(engine, STATEMENT.name, rows, preview)
    scan = monitor.overview(engine, result["dataset"]["id"])
    queue = monitor.alert_query(result["run"]["id"], severity="High", status="Open")
    with engine.connect() as conn:
        first_id = conn.execute(queue.order_by(monitor.alerts.c.at).limit(1)).scalar_one()
    evidence = monitor.alert_detail(engine, first_id)
    report = run_investigation(
        engine, "R002", RULES["R002"].baseline, "Reduce false alarms on rapid payouts."
    )
    return scan, evidence, report


def show_metrics(stage, current, proposed):
    print(f"\n{stage} | {current['cases']} labelled windows")
    print("Payout rule     Alerts   False positives   Missed    Precision    Recall")
    for row in (current, proposed):
        minutes, share = row["config"]
        print(f"{share}% / {minutes} min  {row['alerts']:>7} {row['fp']:>17} {row['fn']:>8}"
              f" {row['precision']:>12.1%} {row['recall']:>9.2%}")


def main():
    engine = create_engine("sqlite://")
    try:
        scan, evidence, report = replay(engine)
    finally:
        engine.dispose()
    print(f"{STATEMENT.name} | synthetic statement")
    print(f"{scan['transactions']:,} posted, {scan['dataset']['skipped']} skipped, "
          f"{scan['alerts']} alerts, {scan['needs_attention']['count']} open high-severity alerts")
    trigger = evidence["trigger"]
    payments = evidence["records"]
    minutes = (max(row["at"] for row in payments) - trigger["at"]) // 60000
    print(f"{evidence['account']} received SGD {trigger['cents'] / 100:,.2f} and paid out "
          f"SGD {evidence['evidence']['related_total'] / 100:,.2f} in {minutes} minutes.")
    print("\nR002 | separate synthetic benchmark | deterministic search")
    if not report["candidate"]:
        print("No candidate passed validation.")
        return
    show_metrics("Validation", report["baseline"], report["candidate"])
    held = report["held_out"]
    show_metrics("Held out", held["baseline"], held["candidate"])
    before, after = held["baseline"], held["candidate"]
    print(f"\nChange in alerts {after['alerts'] - before['alerts']:+d}   "
          f"Change in missed cases {after['fn'] - before['fn']:+d}")
    if store.approval_block(report):
        failed = [k.replace("_", " ") for k, passed in held["checks"]["criteria"].items() if not passed]
        print("Approval blocked | failed " + ", ".join(failed))
    else:
        print("Eligible for analyst review")


if __name__ == "__main__":
    main()
