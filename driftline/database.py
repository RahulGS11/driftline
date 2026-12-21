"""PostgreSQL reads and the analyst review transaction."""

import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import URL, create_engine, text


SGT = timezone(timedelta(hours=8), name="SGT")
COVERAGE_START = datetime(2026, 9, 1, tzinfo=SGT)
STATUSES = {
    "new": "New",
    "in_review": "In review",
    "awaiting_information": "Awaiting information",
    "closed": "Closed",
}
ASSESSMENTS = {
    "needs_context": "More context needed",
    "explained": "Activity explained",
    "refer_for_review": "Refer for further review",
}


def connect():
    url = URL.create(
        "postgresql+psycopg",
        username=os.environ.get("DRIFTLINE_DB_USER", "postgres"),
        password=os.environ["DRIFTLINE_DB_PASSWORD"],
        host="127.0.0.1",
        port=5432,
        database="driftline",
    )
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})


def overview(engine):
    with engine.connect() as conn:
        totals = conn.execute(text("""
            SELECT (SELECT count(*) FROM public.transactions) AS payments,
                   (SELECT count(*) FROM public.cases) AS cases,
                   (SELECT count(*) FROM public.cases WHERE status <> 'closed') AS open_cases,
                   (SELECT count(*) FROM public.alerts) AS alerts
        """)).mappings().one()
        activity = conn.execute(text("""
            SELECT (occurred_at AT TIME ZONE 'Asia/Singapore')::date AS day,
                   count(*) AS payments
            FROM public.transactions
            GROUP BY 1
            ORDER BY 1
        """)).mappings().all()
        rules = conn.execute(text("""
            SELECT rule_id, count(*) AS alerts FROM public.alerts GROUP BY rule_id ORDER BY rule_id
        """)).mappings().all()
    return totals, activity, rules


def case_queue(engine):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT c.case_id, b.name, c.case_date, c.priority, c.status,
                   count(a.alert_id) AS alert_count, max(a.evaluated_at) AS last_alert,
                   (SELECT max(r.review_id) FROM public.analyst_reviews AS r
                    WHERE r.case_id = c.case_id) AS latest_review_id
            FROM public.cases AS c
            JOIN public.customers AS b USING (customer_id)
            JOIN public.alerts AS a ON a.case_id = c.case_id
            GROUP BY c.case_id, b.name
            ORDER BY CASE c.priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                     c.case_date DESC, c.case_id
        """)).mappings().all()


def case_report(engine, case_id, cutoff):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT public.driftline_case_report(:case_id, :cutoff, :coverage_start)
        """), {"case_id": case_id, "cutoff": cutoff, "coverage_start": COVERAGE_START}).scalar_one()


def alert_payments(engine, case_id, alert_id, cutoff):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT t.transaction_id, t.occurred_at, t.amount, l.evidence_role AS direction,
                   CASE WHEN l.evidence_role = 'incoming' THEN sender.display_name
                        ELSE receiver.display_name END AS counterparty,
                   count(*) OVER () AS total_payments
            FROM public.alerts AS a
            JOIN public.alert_transactions AS l USING (alert_id)
            JOIN public.transactions AS t USING (transaction_id)
            JOIN public.accounts AS sender ON sender.account_id = t.sender_account_id
            JOIN public.accounts AS receiver ON receiver.account_id = t.receiver_account_id
            WHERE a.case_id = :case_id AND a.alert_id = :alert_id
              AND a.evaluated_at <= :cutoff AND t.occurred_at <= a.evaluated_at
            ORDER BY t.occurred_at, t.transaction_id
            LIMIT 30
        """), {"case_id": case_id, "alert_id": alert_id, "cutoff": cutoff}).mappings().all()


def review_history(engine, case_id):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT review_id, assessment, notes, created_at
            FROM public.analyst_reviews
            WHERE case_id = :case_id
            ORDER BY review_id DESC
        """), {"case_id": case_id}).mappings().all()


def save_review(engine, case_id, assessment, status, notes, expected_review_id):
    notes = notes.strip()
    if assessment not in ASSESSMENTS or status not in STATUSES:
        raise ValueError("Choose an assessment and a case status.")
    if not notes or len(notes) > 4000:
        raise ValueError("Enter between 1 and 4,000 characters of review notes.")

    with engine.begin() as conn:
        # Lock the case before checking the review version. One review can commit at a time.
        case = conn.execute(text("""
            SELECT case_id FROM public.cases WHERE case_id = :case_id FOR UPDATE
        """), {"case_id": case_id}).scalar_one_or_none()
        if case is None:
            raise ValueError("This case is no longer available.")
        latest_review = conn.execute(text("""
            SELECT max(review_id) FROM public.analyst_reviews WHERE case_id = :case_id
        """), {"case_id": case_id}).scalar_one()
        if latest_review != expected_review_id:
            raise ValueError("A newer review was saved. Reload the form before submitting.")
        review_id = conn.execute(text("""
            INSERT INTO public.analyst_reviews (case_id, assessment, notes)
            VALUES (:case_id, :assessment, :notes)
            RETURNING review_id
        """), {"case_id": case_id, "assessment": assessment, "notes": notes}).scalar_one()
        conn.execute(text("""
            UPDATE public.cases SET status = :status WHERE case_id = :case_id
        """), {"case_id": case_id, "status": status})
    return review_id
