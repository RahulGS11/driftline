BEGIN;

CREATE TABLE public.live_feed (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    coverage_start timestamptz NOT NULL,
    watermark timestamptz,
    CHECK (watermark IS NULL OR watermark >= coverage_start)
);

CREATE TABLE public.live_receipts (
    payment_id text PRIMARY KEY,
    transaction_id bigint UNIQUE NOT NULL REFERENCES public.transactions(transaction_id),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE public.live_jobs (
    job_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id bigint NOT NULL REFERENCES public.cases(case_id),
    cutoff timestamptz NOT NULL,
    rule_ids text[] NOT NULL CHECK (cardinality(rule_ids) > 0),
    question text NOT NULL CHECK (question IN ('baseline', 'movement')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    investigation_id bigint UNIQUE REFERENCES public.investigations(investigation_id),
    UNIQUE (case_id, rule_ids)
);

CREATE INDEX live_jobs_pending_idx ON public.live_jobs(job_id) WHERE investigation_id IS NULL;
COMMIT;
