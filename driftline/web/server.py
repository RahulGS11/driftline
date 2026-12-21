"""Local browser application for importing, monitoring, and optimising rules."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timezone
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel, Field
from sqlalchemy import URL, create_engine, func, or_, select
from starlette.middleware.trustedhost import TrustedHostMiddleware

from driftline.investigation.runner import HOST, MODEL, local_client
from driftline.optimisation import store
from driftline.optimisation.backtest import Backtest, RULES
from driftline.optimisation.fixtures import generate
from driftline.optimisation.investigate import run_investigation
from driftline.optimisation.policy import POLICY, assess
from driftline.web import imports, monitor
from driftline.web.demo import TEMPLATE, demo_csv


ASSETS = Path(__file__).with_name("assets")
LOGGER = logging.getLogger(__name__)

def import_demo(engine):
    data = demo_csv()
    options = imports.get_options("demo.csv", data)
    rows, summary = imports.normalise("demo.csv", data, options)
    return monitor.import_dataset(engine, "Synthetic transaction demo", rows, summary, "Demo")

class Scan(BaseModel):
    rules: list[str] | None = None
    settings: dict = Field(default_factory=dict)


class AlertDecision(BaseModel):
    status: str
    reviewer: str
    notes: str


class RuleDecision(BaseModel):
    approved: bool
    reviewer: str
    notes: str


class InvestigationRequest(BaseModel):
    rule: str
    objective: str = Field(min_length=1, max_length=500)
    use_model: bool = False
    dataset: str | None = None


class ManualBacktest(BaseModel):
    rule: str
    lookback: int = Field(strict=True)
    threshold: int = Field(strict=True)
    split: str = "Validation"
    dataset: str | None = None


def local_database():
    if url := os.getenv("DRIFTLINE_OPTIMISATION_URL"):
        return create_engine(url, pool_pre_ping=True)
    folder = Path.home() / ".driftline"
    folder.mkdir(parents=True, exist_ok=True)
    return create_engine(URL.create("sqlite", database=str(folder / "optimisation.sqlite3")),
                         connect_args={"timeout": 15})


def fetch_model():
    if os.getenv("DRIFTLINE_NO_LLM") == "1":
        return False
    try:
        response = httpx.get(f"{HOST}/api/tags", timeout=1, trust_env=False).raise_for_status()
        return any(MODEL in (item.get("name"), item.get("model")) for item in response.json().get("models", []))
    except (httpx.HTTPError, ValueError, TypeError):
        return False


def date_boundary(value):
    return int(datetime.combine(value, time.min, timezone.utc).timestamp() * 1000) if value else None


def public_proposal(row):
    report = row["report"]
    return {**{k: v for k, v in row.items() if k != "report"},
            "method": report["method"], "objective": report["objective"],
            "candidate": report["candidate"], "held_out": report["held_out"] is not None,
            "approval_block": store.approval_block(report) if row["status"] == "Pending" else None,
            "attempted_model": bool(report.get("attempted_model")) or "Ollama" in report["method"]}


def api(engine=None):
    jobs, lock = {}, Lock()

    @asynccontextmanager
    async def lifespan(app):
        app.state.engine = engine if engine is not None else local_database()
        monitor.initialise(app.state.engine)
        if engine is None and os.getenv("DRIFTLINE_SEED_DEMO", "1") == "1":
            if not monitor.dataset_list(app.state.engine):
                import_demo(app.state.engine)
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="driftline") as executor:
            app.state.executor = executor
            yield
        if engine is None:
            app.state.engine.dispose()

    app = FastAPI(title="driftline", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and request.method != "GET" and origin != f"{request.url.scheme}://{request.headers['host']}":
            return JSONResponse({"detail": "Open driftline directly on its local address."}, status_code=403)
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ValueError)
    async def bad_value(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    def db():
        return app.state.engine

    @lru_cache(maxsize=128)
    def benchmark(rule, lookback, threshold):
        validation = Backtest(db(), rule, generate(rule, "Validation"))
        scored = validation.score((lookback, threshold))
        return {"metrics": scored.metrics(), "segments": scored.segments()}

    def checked_rule(rule_id):
        if rule_id not in RULES:
            raise ValueError("Choose a rule from the Rule Library.")
        return RULES[rule_id]

    def rule_payload():
        rules = []
        for rule_id, rule in RULES.items():
            history = []
            for row in store.history(db(), rule_id):
                metrics = benchmark(rule_id, row["lookback"], row["threshold"])
                history.append({**row, **metrics})
            category, trigger = monitor.STARTER[rule_id]
            rules.append(dict(id=rule_id, name=rule.name, description=rule.description, labels=rule.labels,
                              axes=rule.axes, category=category, trigger=trigger, history=history,
                              severity=monitor.DEFAULTS[rule_id]["severity"], active=history[0]))
        return rules

    def read_file(file):
        content = file.file.read(imports.LIMIT + 1)
        if len(content) > imports.LIMIT:
            raise ValueError("The transaction file exceeds 8 MB.")
        return Path((file.filename or "transactions.csv").replace("\\", "/")).name, content

    def upload_options(raw):
        options = json.loads(raw)
        if not isinstance(options, dict):
            raise ValueError("Choose file mapping options before continuing.")
        if any(value is not None and not isinstance(value, str) for key, value in options.items()
               if key in ("layout", "sheet", "zone", "date_format", "currency")):
            raise ValueError("One or more import options are invalid.")
        return options

    @app.get("/")
    def home():
        return FileResponse(ASSETS / "index.html")

    @app.get("/api/health")
    def health():
        return {"status": "ready", "database": db().dialect.name}

    @app.get("/api/data")
    def workspace():
        return {"datasets": monitor.dataset_list(db()), "settings": monitor.DEFAULTS,
                "rules": rule_payload(), "dispositions": monitor.DISPOSITIONS,
                "model": MODEL, "floor": POLICY["recall_floor"], "policy": POLICY}

    @app.get("/api/model")
    def model_status():
        return {"model": MODEL, "ready": fetch_model(), "import_mapping": True}

    @app.get("/api/template")
    def template():
        return Response(TEMPLATE, media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="driftline_template.csv"'})

    @app.get("/api/demo.csv")
    def demo_export():
        return Response(demo_csv(), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="driftline_demo.csv"'})

    @app.post("/api/demo")
    def load_demo():
        return import_demo(db())

    @app.post("/api/import/inspect")
    def inspect_upload(file: UploadFile = File(), sheet: str | None = None):
        filename, content = read_file(file)
        return imports.get_options(filename, content, sheet or None)

    @app.post("/api/import/suggest")
    def suggest_columns(file: UploadFile = File(), options: str = Form()):
        filename, content = read_file(file)
        selected = upload_options(options)
        mapping, candidates = imports.column_suggestions(filename, content, selected)
        model_mapping, model_status = {}, "not_needed"
        if candidates:
            if not fetch_model():
                model_status = "unavailable"
            else:
                try:
                    from ollama import ResponseError
                except ImportError:
                    model_status = "failed"
                else:
                    try:
                        model_mapping = imports.suggest_with_model(
                            local_client(30), MODEL, selected["layout"], candidates
                        )
                        model_status = "checked"
                    except (ValueError, httpx.HTTPError, ResponseError, ConnectionError, TimeoutError):
                        model_status = "failed"
        return {"mapping": {**mapping, **model_mapping}, "model_count": len(model_mapping), "model_status": model_status}

    def preview_upload(file, options):
        filename, content = read_file(file)
        return filename, *imports.normalise(filename, content, upload_options(options))

    @app.post("/api/import/validate")
    def validate_upload(file: UploadFile = File(), options: str = Form()):
        _, _, summary = preview_upload(file, options)
        return summary

    @app.post("/api/import/commit")
    def upload(file: UploadFile = File(), options: str = Form(), fingerprint: str = Form()):
        filename, rows, summary = preview_upload(file, options)
        if fingerprint != summary["fingerprint"]:
            raise ValueError("The file or mapping changed. Validate the updated preview before importing.")
        return monitor.import_dataset(db(), filename, rows, summary)

    @app.get("/api/overview/{dataset}")
    def dashboard(dataset: str, rule: str | None = None, severity: str | None = None,
                  start: date | None = None, end: date | None = None, run: str | None = None):
        return monitor.overview(db(), dataset, rule, severity, date_boundary(start), date_boundary(end), run)

    @app.post("/api/scan/{dataset}")
    def scan(dataset: str, request: Scan):
        with db().begin() as conn:
            return monitor.scan(conn, dataset, request.settings, request.rules)

    @app.get("/api/transactions/{dataset}")
    def browse_transactions(dataset: str, search: str = "", page: int = Query(1, ge=1, le=1000)):
        with db().connect() as conn:
            monitor.get_dataset(conn, dataset)
            columns = monitor.transactions.c
            query = select(monitor.transactions).where(columns.dataset_id == dataset)
            if search:
                query = query.where(or_(*(column.icontains(search[:120], autoescape=True)
                                         for column in (columns.reference, columns.sender, columns.receiver))))
            total = conn.execute(select(func.count()).select_from(query.subquery())).scalar_one()
            rows = conn.execute(query.order_by(columns.at.desc(), columns.reference)
                                .limit(20).offset((page - 1) * 20)).mappings()
            return {"total": total, "rows": [dict(row) for row in rows]}

    @app.get("/api/alerts/{dataset}")
    def browse_alerts(dataset: str, search: str = "", rule: str | None = None, severity: str | None = None,
                      status: str | None = None, start: date | None = None, end: date | None = None,
                      page: int = Query(1, ge=1, le=1000), run: str | None = None,
                      sort: Literal["oldest", "newest"] = "newest"):
        if start and end and start >= end:
            raise ValueError("The before date must be later than the start date.")
        with db().connect() as conn:
            monitor.get_dataset(conn, dataset)
            current = monitor.get_run(conn, dataset, run)
            if current is None:
                return {"total": 0, "rows": [], "runs": []}
            query = monitor.alert_query(current["id"], rule, severity, status, date_boundary(start),
                                        date_boundary(end), search[:120])
            total = conn.execute(select(func.count()).select_from(query.subquery())).scalar_one()
            trigger_time = monitor.alerts.c.at
            order = trigger_time.asc() if sort == "oldest" else trigger_time.desc()
            rows = conn.execute(query.order_by(order, monitor.alerts.c.id)
                                .limit(20).offset((page - 1) * 20)).mappings()
            return {"total": total, "rows": [dict(row) for row in rows], "runs": monitor.run_list(conn, dataset)}

    @app.get("/api/alert/{alert_id}")
    def alert(alert_id: str):
        return monitor.alert_detail(db(), alert_id)

    @app.post("/api/alert/{alert_id}/decision")
    def decide_alert(alert_id: str, decision: AlertDecision):
        monitor.review_alert(db(), alert_id, decision.status, decision.reviewer, decision.notes)
        return monitor.alert_detail(db(), alert_id)

    @app.post("/api/backtest")
    def compare(request: ManualBacktest):
        rule = checked_rule(request.rule)
        proposed = rule.validate(request.lookback, request.threshold)
        if request.split not in ("Development", "Validation"):
            raise ValueError("Explore on development or validation. Held-out runs are locked to frozen proposals.")
        version = store.history(db(), request.rule)[0]
        baseline = (version["lookback"], version["threshold"])
        evaluation = Backtest(db(), request.rule, generate(request.rule, request.split))
        before, after = evaluation.score(baseline), evaluation.score(proposed)
        checks = assess(after.metrics(), before.metrics())
        result = {"baseline": before.metrics(), "candidate": after.metrics(), "split": request.split,
                  "baseline_segments": before.segments(), "candidate_segments": after.segments(),
                  "missed_examples": after.examples(missed=True),
                  "meets_gate": checks["passed"], "checks": checks, "policy": POLICY}
        if request.dataset:
            result["replay"] = monitor.imported_context(db(), request.dataset, request.rule, baseline, proposed)
        return result

    def prepare_job(job_id, request):
        def update(**values):
            with lock:
                jobs[job_id].update(values)

        def event(step):
            with lock:
                jobs[job_id]["trace"].append(step["tool"])

        try:
            engine = db()
            version = store.history(engine, request.rule)[0]
            baseline = (version["lookback"], version["threshold"])
            context = monitor.imported_context(engine, request.dataset, request.rule, baseline) if request.dataset else None
            model_context = None if context is None else {
                "transactions": context["transactions"], "baseline_alerts": context["baseline"]["alerts"],
                "analyst_dispositions": context["dispositions"],
            }
            client = local_client(30) if request.use_model else None
            report = run_investigation(engine, request.rule, baseline, request.objective,
                                       client=client, model=MODEL, monitoring_context=model_context, on_trace=event)
            report["attempted_model"] = request.use_model
            if context:
                result = report["candidate"]
                report["replay"] = (monitor.imported_context(
                    engine, request.dataset, request.rule, baseline, result["config"]) if result else context)
            event({"tool": "held_out_verification"} if report["held_out"] else {"tool": "verification_complete"})
            update(id=store.save(engine, request.rule, version["version"], report), state="done")
        except ValueError as exc:
            update(state="failed", error=str(exc))
        except Exception:
            LOGGER.exception("Investigation failed")
            update(state="failed", error="The investigation stopped. Check the local server log for details.")

    @app.post("/api/investigate", status_code=202)
    def investigate(request: InvestigationRequest):
        checked_rule(request.rule)
        if not request.objective.strip():
            raise ValueError("Enter an investigation objective.")
        if request.use_model and not fetch_model():
            raise ValueError(f"Start Ollama with {MODEL}, or choose deterministic search.")
        if request.dataset:
            with db().connect() as conn:
                monitor.get_dataset(conn, request.dataset)
        job_id = uuid4().hex
        with lock:
            if sum(job["state"] == "running" for job in jobs.values()) >= 2:
                raise HTTPException(409, "Two investigations are already running. Wait for one to finish.")
            if len(jobs) >= 100:
                for key, job in list(jobs.items()):
                    if job["state"] != "running":
                        del jobs[key]
                        break
            jobs[job_id] = {"state": "running", "trace": []}
        app.state.executor.submit(prepare_job, job_id, request)
        return {"job": job_id}

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        with lock:
            if job_id not in jobs:
                raise HTTPException(404, "This investigation request is no longer running. Check Audit.")
            return {**jobs[job_id], "trace": list(jobs[job_id]["trace"])}

    @app.get("/api/audit")
    def audit():
        rows = [public_proposal(row) for row in store.investigations(db())]
        with db().connect() as conn:
            scans = [dict(row) for row in conn.execute(select(
                monitor.runs, monitor.datasets.c.name.label("dataset_name")
            ).select_from(monitor.runs.join(monitor.datasets)).order_by(
                monitor.runs.c.created_at.desc()).limit(50)).mappings()]
        model_runs = [row for row in rows if row["attempted_model"]]
        grounded = [row for row in model_runs if row["method"].startswith("Local Ollama")]
        return {"proposals": rows, "scans": scans, "model_attempts": len(model_runs),
                "completed_model": len(grounded), "verified_model": sum(row["eligible"] for row in grounded)}

    def proposal(id):
        with db().connect() as conn:
            row = conn.execute(select(store.proposals).where(store.proposals.c.id == id)).mappings().one_or_none()
            if row is None:
                raise HTTPException(404, "Investigation not found.")
            return dict(row)

    @app.get("/api/audit/{id}")
    def get_proposal(id: str):
        row = proposal(id)
        return {**row, "approval_block": store.approval_block(row["report"]) if row["status"] == "Pending" else None}

    @app.get("/api/audit/{id}/export")
    def download(id: str):
        return Response(json.dumps(proposal(id), indent=2), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="driftline_{id[:8]}_audit.json"'})

    @app.post("/api/audit/{id}/decision")
    def decide_rule(id: str, decision: RuleDecision):
        store.review(db(), id, approved=decision.approved, reviewer=decision.reviewer, notes=decision.notes)
        return proposal(id)

    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8502)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    if args.no_llm:
        os.environ["DRIFTLINE_NO_LLM"] = "1"
    uvicorn.run(api(), host=args.bind, port=args.port)


if __name__ == "__main__":
    main()
