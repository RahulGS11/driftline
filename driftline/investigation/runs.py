"""Store investigation runs and their tool traces in PostgreSQL."""

import json

from sqlalchemy import text

from driftline.investigation.runner import (
    MAX_PLANNING_TURNS, MAX_SECONDS, MAX_TOOLS, MODEL, OPTIONS, PROMPT_VERSION, TOOL_VERSION,
)


def start_run(engine, case_id, cutoff, mode, *, client_label=MODEL, prompt_version=PROMPT_VERSION):
    uses_model = mode != "sql_template"
    settings = {
        **OPTIONS, "think": False, "max_tools": MAX_TOOLS, "max_turns": MAX_PLANNING_TURNS + 2,
        "time_limit_seconds": MAX_SECONDS,
    } if uses_model else {}
    if client_label == "scripted-demo":
        settings = {"scripted": True, "max_tools": MAX_TOOLS, "time_limit_seconds": MAX_SECONDS}
    with engine.begin() as conn:
        return conn.execute(text("""
            INSERT INTO public.investigations
                (case_id, as_of, mode, model_id, model_settings, prompt_version, tool_version)
            VALUES (:case_id, :cutoff, :mode, :model, CAST(:settings AS jsonb), :prompt, :tools)
            RETURNING investigation_id
        """), {
            "case_id": case_id, "cutoff": cutoff, "mode": mode, "model": client_label if uses_model else None,
            "settings": json.dumps(settings), "prompt": prompt_version if uses_model else None, "tools": TOOL_VERSION,
        }).scalar_one()


def finish_run(engine, run_id, result):
    with engine.begin() as conn:
        for sequence, step in enumerate(result["trace"], start=1):
            conn.execute(text("""
                INSERT INTO public.tool_calls (investigation_id, sequence, tool_name, arguments, evidence,
                                               status, elapsed_ms, error_message)
                VALUES (:run_id, :sequence, :tool, CAST(:arguments AS jsonb), CAST(:evidence AS jsonb),
                        :status, :elapsed, :error)
            """), {
                "run_id": run_id, "sequence": sequence, "tool": step["tool_name"],
                "arguments": json.dumps(step["arguments"]),
                "evidence": json.dumps(step["evidence"]) if "evidence" in step else None,
                "status": step["status"], "elapsed": step["elapsed_ms"], "error": step.get("error_message"),
            })
        conn.execute(text("""
            UPDATE public.investigations
            SET status = :status, final_report = CAST(:report AS jsonb), error_message = :error,
                elapsed_ms = :elapsed_ms, input_tokens = :input_tokens, output_tokens = :output_tokens
            WHERE investigation_id = :run_id
        """), {
            "run_id": run_id, "status": result["status"], "report": json.dumps(result["report"]),
            "error": result["error"], "elapsed_ms": result["elapsed_ms"],
            "input_tokens": result["input_tokens"], "output_tokens": result["output_tokens"],
        })


def case_runs(engine, case_id):
    with engine.connect() as conn:
        return conn.execute(text("""
            SELECT investigation_id, as_of, mode, model_id, status, started_at, elapsed_ms,
                   input_tokens, output_tokens
            FROM public.investigations WHERE case_id = :case_id
            ORDER BY investigation_id DESC LIMIT 20
        """), {"case_id": case_id}).mappings().all()


def run_detail(engine, case_id, run_id):
    with engine.connect() as conn:
        row = conn.execute(text("""
            SELECT final_report, error_message
            FROM public.investigations WHERE investigation_id = :run_id AND case_id = :case_id
        """), {"run_id": run_id, "case_id": case_id}).mappings().one()
        trace = conn.execute(text("""
            SELECT t.sequence, t.tool_name, t.arguments, t.evidence, t.status, t.elapsed_ms, t.error_message
            FROM public.tool_calls AS t JOIN public.investigations AS i USING (investigation_id)
            WHERE t.investigation_id = :run_id AND i.case_id = :case_id ORDER BY t.sequence
        """), {"run_id": run_id, "case_id": case_id}).mappings().all()
    return row, trace
