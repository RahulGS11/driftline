"""Consume durable investigation jobs using the existing local agent."""

from contextlib import nullcontext
from datetime import datetime, timezone
import os

from sqlalchemy import text

from driftline.investigation.runner import DISCOVERY_PROMPT, investigate
from driftline.investigation.scripted import demo_client
from driftline.investigation.tools import CaseTools, TOOLS, TOOL_SCHEMA
import driftline.investigation.runs as driftline_runs


class LiveCaseTools(CaseTools):
    def __init__(self, engine, report, cutoff, *, case_id, coverage):
        super().__init__(engine, report, cutoff, case_id=case_id, rules_version=os.getenv("DRIFTLINE_RULE_VERSION", "v1"))
        self.coverage = coverage

    def query(self, sql, **parameters):
        return super().query(sql, coverage_start=self.coverage, **parameters)


class ClaimedTransaction:
    """Use the worker's transaction for the existing run and trace writers."""

    def __init__(self, connection):
        self.connection = connection

    def begin(self):
        return nullcontext(self.connection)


def process_next(engine):
    with engine.begin() as connection:
        job = connection.execute(text("""
            SELECT j.job_id, j.case_id, j.cutoff, j.question, f.coverage_start
            FROM public.live_jobs AS j CROSS JOIN public.live_feed AS f
            WHERE j.investigation_id IS NULL
            ORDER BY j.job_id
            LIMIT 1
            FOR UPDATE OF j SKIP LOCKED
        """)).mappings().one_or_none()
        if job is None:
            return False
        print(f"Investigating job {job['job_id']} · case {job['case_id']} · {job['question']}", flush=True)
        snapshot = connection.execute(text("""
            SELECT public.driftline_case_report(:case_id, :cutoff, :coverage_start)
        """), dict(job)).scalar_one()
        if snapshot is None:
            raise ValueError(f"No scoped evidence snapshot was found for job {job['job_id']}.")
        tools = LiveCaseTools(engine, snapshot, job["cutoff"], case_id=job["case_id"], coverage=job["coverage_start"])
        transaction = ClaimedTransaction(connection)
        mode = "adaptive_agent"
        started_at = datetime.now(timezone.utc)
        if os.getenv("DRIFTLINE_NO_LLM") == "1":
            client = demo_client(job["question"])
            result = investigate(mode, job["question"], tools, TOOL_SCHEMA, TOOLS, client_factory=lambda _: client)
            result["report"]["client"] = "scripted-demo"
            run_id = driftline_runs.start_run(transaction, job["case_id"], job["cutoff"], mode,
                                              client_label="scripted-demo")
        elif os.getenv("DRIFTLINE_DISCOVERY") == "1":
            from driftline.investigation.tools import DISCOVERY_TOOL_SCHEMA

            # Follow the payout only when a movement alert has an eligible recipient.
            question, prompt, schema = job["question"], DISCOVERY_PROMPT, DISCOVERY_TOOL_SCHEMA
            if question == "movement" and tools.recipient_ids():
                from driftline.investigation.follow_up import PROMPT, TASK
                from driftline.investigation.payout_tools import PAYOUT_TOOL_SCHEMA, PayoutTools

                question, prompt, schema = TASK, PROMPT, PAYOUT_TOOL_SCHEMA
                tools = PayoutTools(engine, snapshot, job["cutoff"], case_id=job["case_id"],
                                    coverage=job["coverage_start"], rules_version=tools.rules_version)
            result = investigate(mode, question, tools, schema, TOOLS, prompt_version=prompt)
            run_id = driftline_runs.start_run(transaction, job["case_id"], job["cutoff"], mode,
                                              prompt_version=prompt)
        else:
            result = investigate(mode, job["question"], tools, TOOL_SCHEMA, TOOLS)
            run_id = driftline_runs.start_run(transaction, job["case_id"], job["cutoff"], mode)
        connection.execute(text("""
            UPDATE public.investigations SET started_at = :started_at WHERE investigation_id = :run_id
        """), {"started_at": started_at, "run_id": run_id})
        driftline_runs.finish_run(transaction, run_id, result)
        connection.execute(text("""
            UPDATE public.live_jobs SET investigation_id = :run_id WHERE job_id = :job_id
        """), {"job_id": job["job_id"], "run_id": run_id})
    error = f" · {result['error']}" if result["error"] else ""
    print(f"Job {job['job_id']} · report #{run_id} · {result['status']}{error}", flush=True)
    return True
