-- Each row describes one rule at one customer and assessment time.
CREATE OR REPLACE FUNCTION public.evaluate_driftline_rules(
    p_customer_id bigint,
    p_evaluated_at timestamptz,
    p_coverage_start timestamptz
)
RETURNS TABLE (
    rule_id text,
    rule_version text,
    status text,
    reason_code text,
    evaluated_at timestamptz,
    window_start timestamptz,
    window_end timestamptz,
    metrics jsonb,
    evidence_transaction_ids bigint[]
)
LANGUAGE sql
STABLE
STRICT
AS $rules$
    WITH subject AS (
        SELECT a.account_id,
               greatest(c.onboarded_at, p_coverage_start) AS observed_from,
               p_evaluated_at - interval '744 hours' AS baseline_start,
               p_evaluated_at - interval '24 hours' AS day_start,
               p_evaluated_at - interval '2 hours' AS two_hours_start,
               p_evaluated_at - interval '1 hour' AS one_hour_start
        FROM public.customers AS c
        JOIN public.accounts AS a ON a.customer_id = c.customer_id
        WHERE c.customer_id = p_customer_id
          AND a.account_kind = 'monitored'
          AND p_evaluated_at >= greatest(c.onboarded_at, p_coverage_start)
    ),
    inputs AS (
        SELECT s.*,
               incoming.baseline_total,
               incoming.day_total,
               incoming.two_hours_total,
               incoming.distinct_payers,
               incoming.first_hour_total,
               incoming.day_ids,
               incoming.two_hours_ids,
               incoming.first_hour_ids,
               outgoing.second_hour_total,
               outgoing.second_hour_ids
        FROM subject AS s
        CROSS JOIN LATERAL (
            SELECT
                coalesce(sum(t.amount) FILTER (WHERE t.occurred_at <= s.day_start), 0) AS baseline_total,
                coalesce(sum(t.amount) FILTER (WHERE t.occurred_at > s.day_start), 0) AS day_total,
                coalesce(sum(t.amount) FILTER (WHERE t.occurred_at > s.two_hours_start), 0) AS two_hours_total,
                count(DISTINCT t.sender_account_id) FILTER (WHERE t.occurred_at > s.two_hours_start)
                    AS distinct_payers,
                coalesce(sum(t.amount) FILTER (
                    WHERE t.occurred_at > s.two_hours_start AND t.occurred_at <= s.one_hour_start
                ), 0) AS first_hour_total,
                coalesce(array_agg(t.transaction_id ORDER BY t.occurred_at, t.transaction_id) FILTER (
                    WHERE t.occurred_at > s.day_start
                ), '{}'::bigint[]) AS day_ids,
                coalesce(array_agg(t.transaction_id ORDER BY t.occurred_at, t.transaction_id) FILTER (
                    WHERE t.occurred_at > s.two_hours_start
                ), '{}'::bigint[]) AS two_hours_ids,
                coalesce(array_agg(t.transaction_id ORDER BY t.occurred_at, t.transaction_id) FILTER (
                    WHERE t.occurred_at > s.two_hours_start AND t.occurred_at <= s.one_hour_start
                ), '{}'::bigint[]) AS first_hour_ids
            FROM public.transactions AS t
            WHERE t.receiver_account_id = s.account_id
              AND t.sender_account_id <> s.account_id
              AND t.occurred_at > s.baseline_start
              AND t.occurred_at >= s.observed_from
              AND t.occurred_at <= p_evaluated_at
        ) AS incoming
        CROSS JOIN LATERAL (
            SELECT coalesce(sum(t.amount), 0) AS second_hour_total,
                   coalesce(array_agg(t.transaction_id ORDER BY t.occurred_at, t.transaction_id),
                            '{}'::bigint[]) AS second_hour_ids
            FROM public.transactions AS t
            WHERE t.sender_account_id = s.account_id
              AND t.receiver_account_id <> s.account_id
              AND t.occurred_at > s.one_hour_start
              AND t.occurred_at >= s.observed_from
              AND t.occurred_at <= p_evaluated_at
        ) AS outgoing
    ),
    reasons AS (
        SELECT i.*,
               CASE
                   WHEN i.observed_from > i.baseline_start THEN 'insufficient_history'
                   WHEN i.baseline_total = 0 THEN 'zero_baseline'
                   WHEN i.day_total < 10000 THEN 'below_incoming_minimum'
                   -- Multiply both sides to compare exactly, even if the mean repeats.
                   WHEN i.day_total * 30 < i.baseline_total * 5 THEN 'below_history_multiple'
                   ELSE 'incoming_value_spike'
               END AS r1_reason,
               CASE
                   WHEN i.two_hours_total < 10000 THEN 'below_incoming_minimum'
                   WHEN i.distinct_payers < 8 THEN 'too_few_distinct_payers'
                   ELSE 'concentrated_incoming_payers'
               END AS r2_reason,
               CASE
                   WHEN i.first_hour_total < 10000 THEN 'below_first_hour_incoming_minimum'
                   WHEN i.second_hour_total * 5 < i.first_hour_total * 4 THEN 'below_outgoing_ratio'
                   ELSE 'incoming_followed_by_outgoing'
               END AS r3_reason
        FROM inputs AS i
    )
    SELECT 'R1'::text,
           'v1'::text,
           CASE
               WHEN r.r1_reason IN ('insufficient_history', 'zero_baseline') THEN 'unavailable'
               WHEN r.r1_reason = 'incoming_value_spike' THEN 'triggered'
               ELSE 'clear'
           END,
           r.r1_reason,
           p_evaluated_at,
           r.day_start,
           p_evaluated_at,
           jsonb_build_object(
               'incoming_sgd', r.day_total,
               'baseline_start_exclusive', r.baseline_start,
               'baseline_end_inclusive', r.day_start,
               'baseline_days', 30,
               'observed_from', r.observed_from,
               'baseline_total_sgd', CASE WHEN r.observed_from <= r.baseline_start THEN r.baseline_total END,
               'baseline_average_daily_sgd', CASE
                   WHEN r.observed_from <= r.baseline_start AND r.baseline_total > 0 THEN r.baseline_total / 30
               END,
               'incoming_minimum_sgd', 10000,
               'history_multiple_minimum', 5
           ),
           r.day_ids
    FROM reasons AS r
    UNION ALL
    SELECT 'R2', 'v1',
           CASE WHEN r.r2_reason = 'concentrated_incoming_payers' THEN 'triggered' ELSE 'clear' END,
           r.r2_reason,
           p_evaluated_at, r.two_hours_start, p_evaluated_at,
           jsonb_build_object(
               'incoming_sgd', r.two_hours_total,
               'distinct_payers', r.distinct_payers,
               'incoming_minimum_sgd', 10000,
               'distinct_payer_minimum', 8
           ),
           r.two_hours_ids
    FROM reasons AS r
    UNION ALL
    SELECT 'R3', 'v1',
           CASE WHEN r.r3_reason = 'incoming_followed_by_outgoing' THEN 'triggered' ELSE 'clear' END,
           r.r3_reason,
           p_evaluated_at, r.two_hours_start, p_evaluated_at,
           jsonb_build_object(
               'first_hour_incoming_sgd', r.first_hour_total,
               'second_hour_outgoing_sgd', r.second_hour_total,
               'hour_boundary', r.one_hour_start,
               'outgoing_incoming_ratio', r.second_hour_total / nullif(r.first_hour_total, 0),
               'incoming_minimum_sgd', 10000,
               'outgoing_incoming_ratio_minimum', 0.8
           ),
           r.first_hour_ids || r.second_hour_ids
    FROM reasons AS r;
$rules$;
