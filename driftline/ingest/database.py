"""Transactional intake, assessment and investigation scheduling."""

import os
import re

from sqlalchemy import URL, create_engine, text


def connect(password, *, database=None, username=None):
    database = database or os.environ.get("DRIFTLINE_LIVE_DB", "driftline_live")
    if not re.fullmatch(r"driftline_live(?:_[a-z0-9]+)*", database) or len(database) > 63:
        raise ValueError("Use driftline_live or a driftline_live suffix database for the replay.")
    url = URL.create(
        "postgresql+psycopg", host=os.getenv("DRIFTLINE_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DRIFTLINE_DB_PORT", "5432")), database=database,
        username=username or os.environ.get("DRIFTLINE_DB_USER", "postgres"), password=password,
    )
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})


def seed_catalog(engine, coverage, accounts):
    with engine.begin() as conn:
        guard = conn.execute(text("""
            INSERT INTO public.live_feed (coverage_start) VALUES (:coverage)
            ON CONFLICT (singleton) DO NOTHING RETURNING singleton
        """), {"coverage": coverage}).scalar_one_or_none()
        if guard is None:
            raise ValueError("An account catalog is already registered in driftline_live.")
        for account in accounts.values():
            customer = account["customer"]
            customer_id = None
            if customer is not None:
                customer_id = conn.execute(text("""
                    INSERT INTO public.customers (name, business_category, description, onboarded_at)
                    VALUES (:name, :business_category, :description, :onboarded_at)
                    RETURNING customer_id
                """), customer).scalar_one()
            conn.execute(text("""
                INSERT INTO public.accounts (account_id, customer_id, display_name, account_kind)
                VALUES (:account_id, :customer_id, :name, :kind)
            """), {"account_id": account["account_id"], "customer_id": customer_id,
                   "name": account["display_name"], "kind": "monitored" if customer_id is not None else "external"})


def same_payment(item, saved):
    return all(getattr(item, key) == saved[key] for key in (
        "sender_account_id", "receiver_account_id", "amount", "currency", "occurred_at",
    ))


def ingest_group(engine, cutoff, payments, *, version="v1"):
    if version not in {"v1", "v2"}:
        raise ValueError("Unknown rule version.")
    with engine.begin() as conn:
        feed = conn.execute(text("""
            SELECT coverage_start, watermark FROM public.live_feed WHERE singleton FOR UPDATE
        """)).mappings().one_or_none()
        if feed is None:
            raise ValueError("Register a catalog before importing payments.")
        new = []
        for item in payments:
            saved = conn.execute(text("""
                SELECT t.sender_account_id, t.receiver_account_id, t.amount, t.currency, t.occurred_at
                FROM public.live_receipts AS r JOIN public.transactions AS t USING (transaction_id)
                WHERE r.payment_id = :payment_id
            """), {"payment_id": item.payment_id}).mappings().one_or_none()
            if saved is None:
                new.append(item)
            elif not same_payment(item, saved):
                raise ValueError(f"Payment ID {item.payment_id} already exists with different data.")
        if not new:
            return {"payments": 0, "duplicates": len(payments), "alerts": 0, "jobs": 0}
        if cutoff < feed["coverage_start"]:
            raise ValueError(f"Payment {new[0].payment_id} precedes the registered coverage start.")
        if feed["watermark"] is not None and cutoff <= feed["watermark"]:
            raise ValueError(f"Payment {new[0].payment_id} is at or before the committed replay time.")

        account_ids = sorted({key for item in new for key in (item.sender_account_id, item.receiver_account_id)})
        accounts = conn.execute(text("""
            SELECT a.account_id, a.customer_id, c.onboarded_at
            FROM public.accounts AS a LEFT JOIN public.customers AS c USING (customer_id)
            WHERE a.account_id = ANY(CAST(:ids AS bigint[]))
        """), {"ids": account_ids}).mappings().all()
        missing = sorted(set(account_ids) - {row["account_id"] for row in accounts})
        if missing:
            raise ValueError(f"Unregistered account IDs in payment group: {missing}.")
        affected = sorted({row["customer_id"] for row in accounts if row["customer_id"] is not None})
        if any(row["onboarded_at"] and cutoff < row["onboarded_at"] for row in accounts):
            raise ValueError("A payment predates a monitored account's onboarding.")
        for item in new:
            params = {
                "sender": item.sender_account_id, "receiver": item.receiver_account_id,
                "amount": item.amount, "currency": item.currency, "cutoff": cutoff,
            }
            internal_id = conn.execute(text("""
                INSERT INTO public.transactions (sender_account_id, receiver_account_id, amount, currency, occurred_at)
                VALUES (:sender, :receiver, :amount, :currency, :cutoff) RETURNING transaction_id
            """), params).scalar_one()
            conn.execute(text("""
                INSERT INTO public.live_receipts (payment_id, transaction_id) VALUES (:key, :transaction_id)
            """), {"key": item.payment_id, "transaction_id": internal_id})

        alerts, jobs = 0, 0
        for customer_id in affected:
            params = {"customer_id": customer_id, "cutoff": cutoff, "coverage": feed["coverage_start"]}
            if version == "v2":
                from driftline.rules.persist import record_v2

                created = record_v2(conn, cutoff, feed["coverage_start"], customer_id)
            else:
                created = conn.execute(text("""
                    SELECT new_alerts
                    FROM public.record_driftline_batch(:cutoff, :cutoff, :coverage, :customer_id)
                """), params).scalar_one()
            alerts += created
            if created:
                jobs += len(conn.execute(text("""
                    INSERT INTO public.live_jobs (case_id, cutoff, rule_ids, question)
                    SELECT a.case_id, :cutoff, array_agg(DISTINCT a.rule_id ORDER BY a.rule_id),
                           CASE WHEN bool_or(a.rule_id = 'R3' AND a.evaluated_at = :cutoff)
                                THEN 'movement' ELSE 'baseline' END
                    FROM public.alerts AS a
                    WHERE a.customer_id = :customer_id
                      AND a.case_date = (CAST(:cutoff AS timestamptz) AT TIME ZONE 'Asia/Singapore')::date
                      AND a.evaluated_at <= :cutoff
                    GROUP BY a.case_id
                    ON CONFLICT (case_id, rule_ids) DO NOTHING
                    RETURNING job_id
                """), params).all())
        conn.execute(text("UPDATE public.live_feed SET watermark = :cutoff WHERE singleton"), {"cutoff": cutoff})
        return {"payments": len(new), "duplicates": len(payments) - len(new), "alerts": alerts, "jobs": jobs}
