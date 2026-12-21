-- Evidence bundle for the fixed report. All sources are scoped to the case and cutoff.
CREATE OR REPLACE FUNCTION public.driftline_case_report(
    p_case_id bigint,
    p_as_of timestamptz,
    p_coverage_start timestamptz
)
RETURNS jsonb
LANGUAGE sql
STABLE
STRICT
AS $report$
    WITH subject AS (
        SELECT c.case_id, c.customer_id, c.case_date, b.name, b.business_category,
               b.description, b.onboarded_at, a.account_id,
               greatest(b.onboarded_at, p_coverage_start) AS observed_from,
               p_as_of - interval '24 hours' AS recent_start,
               p_as_of - interval '744 hours' AS earlier_start
        FROM public.cases AS c
        JOIN public.customers AS b USING (customer_id)
        JOIN public.accounts AS a USING (customer_id)
        WHERE c.case_id = p_case_id
          AND c.case_date = (p_as_of AT TIME ZONE 'Asia/Singapore')::date
          AND a.account_kind = 'monitored'
          AND p_as_of >= greatest(b.onboarded_at, p_coverage_start)
    ),
    alerts_at_cutoff AS (
        SELECT a.alert_id, a.rule_id, a.rule_version, a.evaluated_at, a.window_start,
               a.window_end, a.metrics
        FROM subject AS s
        JOIN public.alerts AS a USING (case_id)
        WHERE a.evaluated_at <= p_as_of
    ),
    evidence_links AS (
        SELECT link.transaction_id, array_agg(DISTINCT a.rule_id ORDER BY a.rule_id) AS rules
        FROM alerts_at_cutoff AS a
        JOIN public.alert_transactions AS link USING (alert_id)
        GROUP BY link.transaction_id
    ),
    evidence AS (
        SELECT t.transaction_id, t.occurred_at, t.amount, e.rules,
               CASE WHEN t.receiver_account_id = s.account_id THEN 'incoming' ELSE 'outgoing' END
                   AS direction,
               CASE WHEN t.receiver_account_id = s.account_id
                    THEN t.sender_account_id ELSE t.receiver_account_id END AS counterparty_id
        FROM subject AS s
        CROSS JOIN evidence_links AS e
        JOIN public.transactions AS t ON t.transaction_id = e.transaction_id
        WHERE t.occurred_at <= p_as_of
          AND t.occurred_at >= s.observed_from
          AND s.account_id IN (t.sender_account_id, t.receiver_account_id)
    ),
    evidence_preview AS (
        SELECT e.*, a.display_name AS counterparty_name
        FROM evidence AS e
        JOIN public.accounts AS a ON a.account_id = e.counterparty_id
        ORDER BY e.occurred_at, e.transaction_id
        LIMIT 30
    ),
    recent_payments AS (
        SELECT 'incoming' AS direction, t.amount
        FROM subject AS s
        JOIN public.transactions AS t ON t.receiver_account_id = s.account_id
        WHERE t.occurred_at > s.recent_start AND t.occurred_at <= p_as_of
          AND t.occurred_at >= s.observed_from
        UNION ALL
        SELECT 'outgoing', t.amount
        FROM subject AS s
        JOIN public.transactions AS t ON t.sender_account_id = s.account_id
        WHERE t.occurred_at > s.recent_start AND t.occurred_at <= p_as_of
          AND t.occurred_at >= s.observed_from
    ),
    totals AS (
        SELECT coalesce(sum(r.amount) FILTER (WHERE r.direction = 'incoming'), 0) AS incoming_sgd,
               coalesce(sum(r.amount) FILTER (WHERE r.direction = 'outgoing'), 0) AS outgoing_sgd
        FROM recent_payments AS r
    ),
    recipients AS (
        SELECT DISTINCT e.counterparty_id FROM evidence AS e WHERE e.direction = 'outgoing'
    ),
    recipient_history AS (
        SELECT a.account_id, a.display_name, count(t.transaction_id) AS observed_prior_payments,
               coalesce(sum(t.amount), 0) AS observed_prior_total_sgd,
               min(t.occurred_at) AS first_observed_at,
               max(t.occurred_at) AS last_observed_at
        FROM subject AS s
        CROSS JOIN recipients AS recipient
        JOIN public.accounts AS a ON a.account_id = recipient.counterparty_id
        LEFT JOIN public.transactions AS t
            ON t.sender_account_id = s.account_id
           AND t.receiver_account_id = recipient.counterparty_id
           AND t.occurred_at > s.earlier_start
           AND t.occurred_at <= s.recent_start
           AND t.occurred_at >= s.observed_from
        GROUP BY a.account_id, a.display_name
        ORDER BY a.account_id
        LIMIT 30
    )
    SELECT jsonb_build_object(
        'case_id', s.case_id, 'case_date', s.case_date, 'as_of', p_as_of,
        'priority_at_cutoff', (SELECT CASE count(DISTINCT a.rule_id)
            WHEN 3 THEN 'high' WHEN 2 THEN 'medium' WHEN 1 THEN 'standard' ELSE 'none'
        END FROM alerts_at_cutoff AS a),
        'customer', jsonb_build_object(
            'customer_id', s.customer_id, 'name', s.name, 'business_category', s.business_category,
            'description', s.description, 'onboarded_at', s.onboarded_at, 'observed_from', s.observed_from
        ),
        'payment_facts', jsonb_build_object(
            'window_start_exclusive', s.recent_start, 'incoming_sgd', totals.incoming_sgd,
            'outgoing_sgd', totals.outgoing_sgd, 'net_movement_sgd', totals.incoming_sgd - totals.outgoing_sgd
        ),
        'alerts', coalesce((SELECT jsonb_agg(to_jsonb(a) ORDER BY a.evaluated_at, a.rule_id, a.alert_id)
            FROM alerts_at_cutoff AS a), '[]'::jsonb),
        'evidence_count', (SELECT count(*) FROM evidence),
        'evidence_preview_limit', 30,
        'evidence_preview', coalesce((SELECT jsonb_agg(to_jsonb(e) ORDER BY e.occurred_at, e.transaction_id)
            FROM evidence_preview AS e), '[]'::jsonb),
        'recipient_history', jsonb_build_object(
            'start_exclusive', s.earlier_start, 'end_inclusive', s.recent_start,
            'full_window_observed', s.observed_from <= s.earlier_start,
            'recipient_count', (SELECT count(*) FROM recipients),
            'preview_limit', 30,
            'preview', coalesce((SELECT jsonb_agg(to_jsonb(h) ORDER BY h.account_id)
                FROM recipient_history AS h), '[]'::jsonb)
        )
    )
    FROM subject AS s CROSS JOIN totals;
$report$;
