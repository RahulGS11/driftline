"""Replay an ordered payment CSV and investigate new alert combinations."""

import argparse
import csv
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from getpass import getpass
from pathlib import Path
from threading import Event
from time import sleep

from driftline.ingest.payments import payment_groups, read_catalog, read_payments


HERE = Path(__file__).resolve().parents[2]
FIXTURE = HERE / "fixtures" / "payments.csv"
CATALOG = HERE / "fixtures" / "accounts.json"


def replay(engine, rows, interval):
    from driftline.ingest.database import ingest_group

    totals = Counter()
    for offset, (cutoff, group) in enumerate(payment_groups(rows)):
        if offset and interval:
            sleep(interval)
        result = ingest_group(engine, cutoff, group)
        totals.update(result)
        print(f"{cutoff.isoformat()} · {result['payments']} new · {result['duplicates']} replayed · "
              f"{result['alerts']} alerts · {result['jobs']} queued", flush=True)
    print(f"Replay totals {dict(totals)}", flush=True)
    return totals


def worker(engine, done=None, continuously=False, cancelled=None):
    from driftline.investigation.worker import process_next

    while cancelled is None or not cancelled.is_set():
        if process_next(engine):
            continue
        if done is not None:
            if done.is_set():
                # The importer may have committed between the empty lookup and the event.
                while (cancelled is None or not cancelled.is_set()) and process_next(engine):
                    pass
                return
            done.wait(0.4)
        elif continuously:
            sleep(0.5)
        else:
            return


def verify_demo(engine):
    from sqlalchemy import text

    with engine.connect() as conn:
        actual = conn.execute(text("""
            SELECT (SELECT count(*) FROM public.live_receipts) AS payments,
                   (SELECT count(*) FROM public.cases) AS cases,
                   (SELECT count(*) FROM public.live_jobs) AS jobs
        """)).mappings().one()
        jobs = conn.execute(text("""
            SELECT rule_ids, question, i.status
            FROM public.live_jobs AS j LEFT JOIN public.investigations AS i USING (investigation_id)
            ORDER BY job_id
        """)).mappings().all()
        latest = conn.execute(text("""
            SELECT public.driftline_case_report(j.case_id, j.cutoff, f.coverage_start)
            FROM public.live_jobs AS j CROSS JOIN public.live_feed AS f
            ORDER BY j.job_id DESC LIMIT 1
        """)).scalar_one_or_none()
    require = (actual["payments"], actual["cases"], actual["jobs"]) == (12, 1, 3)
    expected = [(["R1"], "baseline"), (["R1", "R2"], "baseline"), (["R1", "R2", "R3"], "movement")]
    if not require or [(row["rule_ids"], row["question"]) for row in jobs] != expected:
        raise ValueError("Demo database did not match the 12-payment, one-case, three-job fixture.")
    if latest is None or latest["evidence_count"] != 9 or (
        latest["payment_facts"]["incoming_sgd"], latest["payment_facts"]["outgoing_sgd"]
    ) != (28000, 25200):
        raise ValueError("Latest demo report did not match the nine linked payments and expected totals.")
    print("Demo verified · 12 payments · 1 case · 3 investigation jobs")
    print("Reports " + ", ".join(row["status"] or "queued" for row in jobs))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    catalog = commands.add_parser("register", help="Register account metadata and dataset coverage in the empty replay database.")
    catalog.add_argument("--catalog", type=Path, default=CATALOG)
    validate = commands.add_parser("validate", help="Validate the CSV without connecting to PostgreSQL.")
    validate.add_argument("csv", type=Path, nargs="?", default=FIXTURE)
    for action in ("replay", "demo"):
        command = commands.add_parser(action, help="Ingest payments" + (" and run the worker." if action == "demo" else "."))
        command.add_argument("csv", type=Path, nargs="?", default=FIXTURE)
        command.add_argument("--seconds", type=float, default=1, help="Pause between groups in real seconds.")
    consumer = commands.add_parser("worker", help="Run queued local investigations.")
    consumer.add_argument("--watch", action="store_true", help="Keep waiting for new jobs.")
    commands.add_parser("verify-demo", help="Check the saved counts and queued questions of the packaged demo.")
    args = parser.parse_args()
    try:
        if args.command in ("validate", "replay", "demo"):
            rows = read_payments(args.csv)
        if args.command == "validate":
            print(f"Validated {len(rows)} distinct payments from {args.csv.name}.")
            return
        if args.command in ("replay", "demo") and not 0 <= args.seconds <= 10:
            raise ValueError("Replay speed must be between 0 and 10 seconds per timestamp.")
        from driftline.ingest.database import connect, seed_catalog

        password = getpass("Local PostgreSQL password: ")
        if not password:
            raise ValueError("Enter the local PostgreSQL password.")
        engine = connect(password)
        if args.command == "register":
            coverage, accounts = read_catalog(args.catalog)
            seed_catalog(engine, coverage, accounts)
            print(f"Catalog registered · {len(accounts)} accounts · coverage starts {coverage.isoformat()}")
        elif args.command == "replay":
            replay(engine, rows, args.seconds)
        elif args.command == "demo":
            done = Event()
            cancelled = Event()
            with ThreadPoolExecutor(max_workers=1) as executor:
                background = executor.submit(worker, engine, done, cancelled=cancelled)
                try:
                    replay(engine, rows, args.seconds)
                except BaseException:
                    cancelled.set()
                    raise
                finally:
                    done.set()
                background.result()
        elif args.command == "worker":
            worker(engine, continuously=args.watch)
        else:
            verify_demo(engine)
    except (OSError, TypeError, ValueError, KeyError, csv.Error) as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
