"""Persist one v2 assessment using the same transaction as intake."""

from decimal import Decimal
import json

from sqlalchemy import text

from driftline.rules.v2 import CONTEXT, THRESHOLDS, materially_worse, triggers


def record_v2(conn, cutoff, coverage, customer_id):
    args = {"customer": customer_id, "cutoff": cutoff, "coverage": coverage}
    rows = conn.execute(text("""
        SELECT r.*, r.metrics::text AS metrics_json, c.business_category, ac.account_id
        FROM public.evaluate_driftline_rules(:customer, :cutoff, :coverage) AS r
        JOIN public.customers AS c ON c.customer_id = :customer
        JOIN public.accounts AS ac ON ac.customer_id = c.customer_id AND ac.account_kind = 'monitored'
        ORDER BY r.rule_id
    """), args).mappings().all()
    eligible = []
    for row in rows:
        metrics = json.loads(row["metrics_json"], parse_float=Decimal)
        if triggers(row["rule_id"], metrics, row["business_category"]):
            eligible.append((row, metrics))
    if not eligible:
        return 0

    # The case row also serializes concurrent writers for the same customer-day.
    case_id = conn.execute(text("""
        INSERT INTO public.cases (customer_id, case_date)
        VALUES (:customer, (CAST(:cutoff AS timestamptz) AT TIME ZONE 'Asia/Singapore')::date)
        ON CONFLICT (customer_id, case_date) DO UPDATE SET case_date = excluded.case_date
        RETURNING case_id
    """), args).scalar_one()
    previous = dict(conn.execute(text("""
        SELECT DISTINCT ON (rule_id) rule_id, metrics::text
        FROM public.alerts
        WHERE case_id = :case AND rule_version = 'v2' AND evaluated_at <= :cutoff
        ORDER BY rule_id, evaluated_at DESC
    """), {"case": case_id, "cutoff": cutoff}).all())

    count = 0
    for row, metrics in eligible:
        rule = row["rule_id"]
        last = json.loads(previous[rule], parse_float=Decimal) if rule in previous else None
        if not materially_worse(rule, metrics, last):
            continue
        amount, context = THRESHOLDS[rule]
        volume, payers = CONTEXT.get(row["business_category"], (0, 0))
        policy = {"business_category": row["business_category"]}
        if rule == "R1":
            policy["incoming_minimum_sgd"] = max(amount, volume * context)
        elif rule == "R2":
            policy.update(incoming_minimum_sgd=amount, distinct_payer_minimum=max(context, payers + 1))
        else:
            policy.update(incoming_minimum_sgd=amount, outgoing_incoming_ratio_minimum=context / 100)
        alert_id = conn.execute(text("""
            INSERT INTO public.alerts
                (case_id, customer_id, rule_id, rule_version, evaluated_at, window_start, window_end, metrics)
            VALUES (:case, :customer, :rule, 'v2', :cutoff, :start, :end,
                    CAST(:metrics AS jsonb) || CAST(:policy AS jsonb))
            ON CONFLICT (customer_id, rule_id, rule_version, evaluated_at) DO NOTHING
            RETURNING alert_id
        """), {**args, "case": case_id, "rule": rule, "start": row["window_start"], "end": row["window_end"],
               "metrics": row["metrics_json"], "policy": json.dumps(policy)}).scalar_one_or_none()
        if alert_id is None:
            continue
        conn.execute(text("""
            INSERT INTO public.alert_transactions (alert_id, transaction_id, evidence_role)
            SELECT :alert, t.transaction_id,
                   CASE WHEN t.receiver_account_id = :account THEN 'incoming' ELSE 'outgoing' END
            FROM public.transactions AS t WHERE t.transaction_id = ANY(CAST(:ids AS bigint[]))
        """), {"alert": alert_id, "account": row["account_id"], "ids": row["evidence_transaction_ids"]})
        count += 1

    if count:
        conn.execute(text("""
            UPDATE public.cases AS c SET priority = (
                SELECT CASE count(DISTINCT rule_id) WHEN 3 THEN 'high' WHEN 2 THEN 'medium' ELSE 'standard' END
                FROM public.alerts WHERE case_id = :case
            ) WHERE c.case_id = :case
        """), {"case": case_id})
    return count
