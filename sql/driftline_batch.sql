-- Record triggered rule results for an inclusive series of assessment times.
-- A single timestamp also works for an individually labelled snapshot.
CREATE OR REPLACE FUNCTION public.record_driftline_batch(
    p_from timestamptz,
    p_through timestamptz,
    p_coverage_start timestamptz,
    p_customer_id bigint DEFAULT NULL
)
RETURNS TABLE (
    snapshots_evaluated bigint,
    triggered_results bigint,
    cases_touched bigint,
    new_alerts bigint,
    new_evidence_links bigint
)
LANGUAGE plpgsql
AS $batch$
DECLARE
    touched_ids bigint[];
BEGIN
    IF p_from IS NULL OR p_through IS NULL OR p_coverage_start IS NULL
       OR NOT isfinite(p_from) OR NOT isfinite(p_through) OR NOT isfinite(p_coverage_start)
       OR p_from > p_through OR p_from < p_coverage_start THEN
        RAISE EXCEPTION 'Supply finite assessment times in order, at or after the dataset start.';
    END IF;

    WITH snapshots AS MATERIALIZED (
        SELECT c.customer_id, a.account_id, tick.evaluated_at,
               (tick.evaluated_at AT TIME ZONE 'Asia/Singapore')::date AS case_date
        FROM generate_series(p_from, p_through, interval '30 minutes') AS tick(evaluated_at)
        JOIN public.customers AS c ON c.onboarded_at <= tick.evaluated_at
        JOIN public.accounts AS a ON a.customer_id = c.customer_id
        WHERE a.account_kind = 'monitored'
          AND (p_customer_id IS NULL OR c.customer_id = p_customer_id)
    ),
    triggered AS MATERIALIZED (
        SELECT s.customer_id, s.account_id, s.case_date,
               r.rule_id, r.rule_version, r.reason_code, r.evaluated_at,
               r.window_start, r.window_end, r.metrics, r.evidence_transaction_ids
        FROM snapshots AS s
        CROSS JOIN LATERAL public.evaluate_driftline_rules(
            s.customer_id, s.evaluated_at, p_coverage_start
        ) AS r
        WHERE r.status = 'triggered'
    ),
    saved_cases AS (
        INSERT INTO public.cases (customer_id, case_date)
        SELECT DISTINCT r.customer_id, r.case_date
        FROM triggered AS r
        ORDER BY r.customer_id, r.case_date
        -- Return the ID of an existing case while preserving its status.
        ON CONFLICT (customer_id, case_date) DO UPDATE
            SET case_date = excluded.case_date
        RETURNING case_id, customer_id, case_date
    ),
    saved_alerts AS (
        INSERT INTO public.alerts
            (case_id, customer_id, rule_id, rule_version, evaluated_at, window_start, window_end, metrics)
        SELECT c.case_id, r.customer_id, r.rule_id, r.rule_version, r.evaluated_at,
               r.window_start, r.window_end, r.metrics || jsonb_build_object('reason_code', r.reason_code)
        FROM triggered AS r
        JOIN saved_cases AS c USING (customer_id, case_date)
        ORDER BY c.case_id, r.evaluated_at, r.rule_id, r.rule_version
        ON CONFLICT (customer_id, rule_id, rule_version, evaluated_at) DO NOTHING
        RETURNING alert_id, customer_id, rule_id, rule_version, evaluated_at
    ),
    saved_links AS (
        INSERT INTO public.alert_transactions (alert_id, transaction_id, evidence_role)
        SELECT a.alert_id, t.transaction_id,
               CASE WHEN t.receiver_account_id = r.account_id THEN 'incoming' ELSE 'outgoing' END
        FROM saved_alerts AS a
        JOIN triggered AS r USING (customer_id, rule_id, rule_version, evaluated_at)
        CROSS JOIN LATERAL unnest(r.evidence_transaction_ids) AS evidence(transaction_id)
        JOIN public.transactions AS t ON t.transaction_id = evidence.transaction_id
        RETURNING alert_id
    )
    SELECT (SELECT count(*) FROM snapshots),
           (SELECT count(*) FROM triggered),
           (SELECT count(*) FROM saved_cases),
           (SELECT count(*) FROM saved_alerts),
           (SELECT count(*) FROM saved_links),
           (SELECT array_agg(case_id) FROM saved_cases)
    INTO snapshots_evaluated, triggered_results, cases_touched, new_alerts,
         new_evidence_links, touched_ids;

    -- Use a new statement so that this aggregation sees the stored alerts.
    WITH priorities AS (
        SELECT a.case_id, CASE count(DISTINCT a.rule_id)
                   WHEN 3 THEN 'high'
                   WHEN 2 THEN 'medium'
                   ELSE 'standard'
               END AS priority
        FROM public.alerts AS a
        WHERE a.case_id = ANY(touched_ids)
        GROUP BY a.case_id
    )
    UPDATE public.cases AS c
    SET priority = p.priority
    FROM priorities AS p
    WHERE c.case_id = p.case_id AND c.priority IS DISTINCT FROM p.priority;

    RETURN NEXT;
END;
$batch$;
