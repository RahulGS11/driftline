"""Single local workspace for payment replay, investigations and evaluation."""

from functools import partial
from html import escape
import json
import os
from pathlib import Path

import httpx
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from driftline.ingest.replay import ReplayService
from driftline.app.brand import AMBER, BORDER, COBALT, FIGURE_FONT, ICON, PAPER, SLATE, stylesheet, wordmark


ROOT = Path(__file__).resolve().parents[2]
from driftline.ingest.cli import FIXTURE
from driftline.ingest.database import connect, ingest_group
from driftline.investigation.worker import process_next
from driftline.ingest.payments import payment_groups, read_payments
from driftline.investigation.runner import HOST, MODEL
import driftline.app.components as base
import driftline.database as db
import driftline.investigation.runs as driftline_runs
from driftline.app.case_brief import brief, counterparty_flows, describe, export_html, sgt
from driftline.app.import_view import import_section
from driftline.app.ui_format import markdown_literal, money, money_axis


ARCHIVE = ROOT / "evaluation_archive"
NAVIGATION = (
    ("Rule Optimisation", ":material/tune:"),
    ("Overview", ":material/space_dashboard:"),
    ("Payments", ":material/swap_horiz:"),
    ("Cases", ":material/folder_open:"),
    ("Evaluation", ":material/monitoring:"),
)


@st.cache_resource
def engine():
    return connect(os.environ["DRIFTLINE_DB_PASSWORD"])


@st.cache_resource
def replay_service():
    ingest = partial(ingest_group, version=os.getenv("DRIFTLINE_RULE_VERSION", "v1"))
    return ReplayService(engine(), payment_groups, ingest, process_next)


@st.cache_data(ttl=5, show_spinner=False)
def model_ready():
    if os.getenv("DRIFTLINE_NO_LLM") == "1":
        return False
    try:
        with httpx.Client(timeout=0.8, trust_env=False) as client:
            models = client.get(f"{HOST}/api/tags").raise_for_status().json().get("models", [])
        return any(item.get("name") == MODEL or item.get("model") == MODEL for item in models)
    except (httpx.HTTPError, ValueError):
        return False


def metric_row(values):
    for column, (label, value) in zip(st.columns(len(values)), values):
        column.metric(label, markdown_literal(value) if isinstance(value, str) else value, border=True)


def database_stats():
    with engine().connect() as conn:
        return conn.execute(text("""
            SELECT f.watermark,
                   (SELECT count(*) FROM public.live_receipts) AS payments,
                   (SELECT count(*) FROM public.cases WHERE status <> 'closed') AS open_cases,
                   (SELECT count(*) FROM public.live_jobs WHERE investigation_id IS NULL) AS pending,
                   (SELECT count(*) FROM public.live_jobs WHERE investigation_id IS NOT NULL) AS saved
            FROM public.live_feed AS f WHERE f.singleton
        """)).mappings().one()


def payment_rows():
    with engine().connect() as conn:
        return conn.execute(text("""
            SELECT r.payment_id, t.occurred_at, t.amount, s.display_name AS sender, d.display_name AS receiver
            FROM public.live_receipts AS r JOIN public.transactions AS t USING (transaction_id)
            JOIN public.accounts AS s ON s.account_id = t.sender_account_id
            JOIN public.accounts AS d ON d.account_id = t.receiver_account_id
            ORDER BY r.transaction_id DESC LIMIT 100
        """)).mappings().all()


def payment_table(rows):
    if rows:
        st.dataframe([{
            "Payment": row["payment_id"], "Time · SGT": base.sgt_text(row["occurred_at"]),
            "Sender": row["sender"], "Receiver": row["receiver"], "Amount (SGD)": money(row["amount"]),
        } for row in rows], width="stretch", hide_index=True,
            column_config={"Amount (SGD)": st.column_config.TextColumn(alignment="right")})
    else:
        st.info("Payments will show here as they are received.")


def session_status(service):
    work = service.snapshot()
    status = work["status"]
    if status == "Ready":
        return
    if work["total"]:
        st.progress(work["processed"] / work["total"], text=f"{work['processed']}/{work['total']} rows processed")
    message = (f"{status} · {work['payments']:,} new payments · {work['duplicates']:,} duplicates skipped · "
               f"{work['alerts']:,} alerts · {work['jobs']:,} investigations queued")
    if work["error"]:
        st.error(f"{message}. {markdown_literal(work['error'])}")
    elif status == "Completed":
        st.success(message)
    else:
        st.caption(message)


@st.fragment(run_every="2s")
def overview():
    service = replay_service()
    try:
        stats = database_stats()
        recent = payment_rows()[:8]
    except SQLAlchemyError:
        st.error("PostgreSQL is unavailable. This page retries while it is open.")
        return
    ready = os.getenv("DRIFTLINE_NO_LLM") == "1" or model_ready()
    active = service.snapshot()["status"] in {"Running", "Finishing", "Stopping"}
    metric_row([("Payments received", f"{stats['payments']:,}"), ("Open cases", f"{stats['open_cases']:,}"),
                ("Investigations pending", f"{stats['pending']:,}"), ("Saved investigations", f"{stats['saved']:,}")])

    with st.container(border=True, key="recent_payments"):
        heading, actions = st.columns([2, 3], vertical_alignment="center")
        heading.subheader("Recent payments")
        if stats["watermark"]:
            heading.caption(f"Last processed · {base.sgt_text(stats['watermark'])} SGT")
        with actions:
            with st.container(horizontal=True, horizontal_alignment="right", key="payment_actions"):
                if st.button("Replay sample", type="primary", disabled=active, icon=":material/play_arrow:",
                             help="Replay the bundled synthetic payments."):
                    service.start(read_payments(FIXTURE), 1.4, run_agent=ready)
                    active = True
                if stats["pending"] and st.button("Run pending investigations", disabled=active or not ready):
                    service.start([], 0, run_agent=True)
                    active = True
                if active and st.button("Stop", icon=":material/stop:"):
                    service.stop()
        if not ready and stats["pending"]:
            st.caption("Start the local model to run queued investigations. Payment detection is available.")
        session_status(service)
        payment_table(recent)


def payments():
    service = replay_service()
    import_section(engine(), service, model_ready(), scripted=os.getenv("DRIFTLINE_NO_LLM") == "1")
    payment_history()


@st.fragment(run_every="2s")
def payment_history():
    service = replay_service()
    session_status(service)
    st.subheader("Payment history")
    query = st.text_input("Filter recent payments", placeholder="Payment ID, sender or receiver").casefold().strip()
    try:
        recent = payment_rows()
    except SQLAlchemyError:
        st.error("Payment history could not be loaded. Check the local PostgreSQL service.")
        return
    matches = [row for row in recent if not query or any(
        query in row[key].casefold() for key in ("payment_id", "sender", "receiver")
    )]
    if recent and not matches:
        st.info("No matches in the 100 most recent payments.")
    else:
        payment_table(matches)


def case_snapshot(case, cutoff=None):
    with engine().connect() as conn:
        report = conn.execute(text("""
            SELECT public.driftline_case_report(:case, :cutoff, coverage_start)
            FROM public.live_feed WHERE singleton
        """), {"case": case["case_id"], "cutoff": cutoff or case["last_alert"]}).scalar_one()
        jobs = conn.execute(text("""
            SELECT j.job_id, j.rule_ids, j.cutoff, j.investigation_id, i.status
            FROM public.live_jobs AS j LEFT JOIN public.investigations AS i USING (investigation_id)
            WHERE j.case_id = :case ORDER BY j.job_id DESC
        """), {"case": case["case_id"]}).mappings().all()
    return report, jobs


def chart(figure, height, y_title, key):
    figure.update_layout(
        template="plotly_dark",
        paper_bgcolor="#101F36",
        plot_bgcolor="#101F36",
        font={"family": "Space Grotesk, Segoe UI, sans-serif", "color": PAPER},
        hoverlabel={"bgcolor": "#0B1B33", "bordercolor": BORDER, "font_color": PAPER},
        height=height,
        margin={"l": 24, "r": 24, "t": 24, "b": 24},
        yaxis_title=y_title,
    )
    figure.update_xaxes(gridcolor=BORDER, zerolinecolor=BORDER, tickfont={"color": SLATE})
    figure.update_yaxes(gridcolor=BORDER, zerolinecolor=BORDER, tickfont={"family": FIGURE_FONT, "color": SLATE})
    st.plotly_chart(figure, key=key, width="stretch", theme=None, config={"displayModeBar": False})


def network(report):
    flows = counterparty_flows(report)
    if not flows:
        return
    labels = [report["customer"]["name"]]
    starts, ends, values, colors = [], [], [], []
    node_colors = [COBALT]
    for (direction, account, name), amount in sorted(flows.items()):
        index = len(labels)
        labels.append(f"{name} · {account}")
        starts.append(index if direction == "incoming" else 0)
        ends.append(0 if direction == "incoming" else index)
        values.append(float(amount))
        colors.append("rgba(91,140,255,0.45)" if direction == "incoming" else "rgba(240,185,122,0.45)")
        node_colors.append(COBALT if direction == "incoming" else AMBER)
    figure = go.Figure(go.Sankey(
        node=dict(label=labels, pad=15, thickness=14, color=node_colors),
        link=dict(source=starts, target=ends, value=values, color=colors),
        valuesuffix=" SGD", valueformat=",.2f",
    ))
    st.subheader("Counterparty flows")
    chart(figure, min(620, max(300, len(labels) * 26)), None, "counterparty_flows")
    st.caption(f"Grouped from {len(report['evidence_preview'])} of {report['evidence_count']} linked payments. "
               "Arrows show payment direction. A matching inflow and outflow does not establish a commercial link.")


def payment_timeline(report):
    preview = report["evidence_preview"]
    if not preview:
        return
    figure = go.Figure()
    for direction, color in (("incoming", COBALT), ("outgoing", AMBER)):
        rows = [row for row in preview if row["direction"] == direction]
        if not rows:
            continue
        sign = 1 if direction == "incoming" else -1
        figure.add_bar(
            x=[base.at_sgt(row["occurred_at"]).replace(tzinfo=None).isoformat() for row in rows],
            y=[sign * float(row["amount"]) for row in rows], name=direction.title(), marker_color=color,
            customdata=[(f"TXN-{row['transaction_id']}", money_axis(row["amount"])) for row in rows],
            hovertemplate="%{customdata[0]} · %{customdata[1]}<br>%{x|%d %b, %H:%M}<extra></extra>",
        )
    figure.update_layout(barmode="relative", legend={"orientation": "h"})
    figure.update_xaxes(title="Singapore time")
    figure.update_yaxes(tickformat=",.0f")
    st.subheader("Linked payment timeline")
    chart(figure, 300, "SGD", "workbench_timeline")
    st.caption(f"Showing {len(preview):,} of {report['evidence_count']:,} linked payments through {sgt(report['as_of'])}.")


def case_brief_panel(case, latest, runs):
    matching = next((key for key, run in runs.items() if run["as_of"] == case["last_alert"]), None)
    ids = [None, *runs]
    chosen = st.selectbox("Brief cutoff", ids, index=ids.index(matching), key=f"brief_cutoff_{case['case_id']}",
                          format_func=lambda key: "Latest alert evidence" if key is None else (
                              f"Run #{key} · {base.sgt_text(runs[key]['as_of'])} SGT · {runs[key]['status'].title()}"
                          ))
    snapshot = latest
    draft, status = None, None
    if chosen is not None:
        record = runs[chosen]
        if record["as_of"] != case["last_alert"]:
            snapshot = case_snapshot(case, record["as_of"])[0]
        saved, _ = driftline_runs.run_detail(engine(), case["case_id"], chosen)
        draft, status = saved["final_report"], record["status"]
    if not snapshot:
        st.info("No alert evidence is saved at this cutoff.")
        return
    summary, observations, ai, checks = brief(snapshot, draft, chosen, status)
    with st.container(border=True, key="case_brief"):
        st.subheader("Investigation brief")
        st.caption(f"Cutoff {sgt(snapshot['as_of'])} · {snapshot['priority_at_cutoff'].title()} priority")
        st.text(summary, width="stretch")
        st.markdown("#### Why this case was flagged")
        for obs in observations:
            st.text(f"{obs['reference']} · {obs['text']}", width="stretch")
        if ai:
            st.markdown("#### Additional checked observations")
            for obs in ai:
                st.text(f"{obs['reference']} · {obs['text']}", width="stretch")

    follow_up = (draft or {}).get("follow_up")
    if follow_up:
        with st.container(border=True, key="payout_follow_up"):
            st.subheader("Priority follow-up")
            show_follow_up(follow_up)
        refs = " · ".join(dict.fromkeys(item["evidence_id"] for item in follow_up["references"]))
        checks = [("Priority follow-up", follow_up["text"], refs or "Manual review",
                   "Action supported by recipient evidence." if refs else "The investigation did not complete."), *checks]

    st.subheader("Recommended next steps")
    for number, (title, action, ref, reason) in enumerate(checks[1:] if follow_up else checks, 1):
        with st.container(border=True, key=f"review_step_{number}"):
            st.markdown(f"**{number}. {markdown_literal(title)}**")
            st.text(action, width="stretch")
            st.caption(markdown_literal(f"{ref} · {reason}"))
    with st.expander("Linked payment references"):
        st.caption(f"Showing {len(snapshot['evidence_preview'])} of {snapshot['evidence_count']} linked payments at this cutoff.")
        base.table([{"Reference": f"TXN-{row['transaction_id']}", "Counterparty": row["counterparty_name"],
                     "Direction": row["direction"].title(), "Amount (SGD)": money(row["amount"])}
                    for row in snapshot["evidence_preview"]])
    st.download_button("Download investigation brief", export_html(snapshot, summary, observations, ai, checks),
                       file_name=f"driftline_case_{case['case_id']}.html", mime="text/html")


def evidence_panel(case, report):
    st.subheader("Rule evidence")
    alerts = {alert["alert_id"]: alert for alert in report["alerts"]}
    if alerts:
        alert_id = st.selectbox(
            "Alert", list(alerts), format_func=lambda key: (
                f"{alerts[key]['rule_id']} · {base.RULES.get(alerts[key]['rule_id'], alerts[key]['rule_id'])}"
                f" · {sgt(alerts[key]['evaluated_at'])}"
            ), key=f"workbench_alert_{case['case_id']}",
        )
        alert = alerts[alert_id]
        st.text(describe(alert), width="stretch")
        st.caption(f"Window after {sgt(alert['window_start'])} through {sgt(alert['window_end'])}"
                   f" · rule version {alert['rule_version']}")
        payments = db.alert_payments(engine(), case["case_id"], alert_id, case["last_alert"])
        if payments:
            payment_table_for_evidence = [{
                "Payment": f"TXN-{row['transaction_id']}", "Time · SGT": base.sgt_text(row["occurred_at"]),
                "Direction": row["direction"].title(), "Counterparty": row["counterparty"],
                "Amount (SGD)": money(row["amount"]),
            } for row in payments]
            st.dataframe(payment_table_for_evidence, width="stretch", hide_index=True,
                         column_config={"Amount (SGD)": st.column_config.TextColumn(alignment="right")})
            st.caption(f"Showing {len(payments):,} of {payments[0]['total_payments']:,} linked payments.")
        else:
            st.info("This alert has no stored payment links.")
    history = report["recipient_history"]
    with st.expander("Outgoing counterparty history"):
        if not history["preview"]:
            st.caption("No outgoing counterparties are linked to these alerts.")
            return
        st.caption(f"Observed payments before the recent 24-hour window · "
                   f"{len(history['preview']):,} of {history['recipient_count']:,} linked recipients.")
        if not history["full_window_observed"]:
            st.caption("Only part of the history window is covered by the available data.")
        base.table([{
            "Recipient": row["display_name"], "Prior payments": row["observed_prior_payments"],
            "Prior amount (SGD)": money(row["observed_prior_total_sgd"]),
            "Last observed · SGT": sgt(row["last_observed_at"]) if row["last_observed_at"] else "None observed",
        } for row in history["preview"]])


def cases():
    st.subheader("Case queue")
    filters, controls = st.columns([3, 1], vertical_alignment="bottom")
    with filters:
        status = st.selectbox("Case status", ["All", *db.STATUSES.values()])
    with controls:
        st.button("Refresh queue", width="stretch")
    queue = [row for row in db.case_queue(engine()) if status in {"All", db.STATUSES[row["status"]]}]
    if not queue:
        st.info("No cases match this view. Run the sample from Overview to inspect a case.")
        return
    by_id = {row["case_id"]: row for row in queue}
    st.dataframe([{
        "Case": row["case_id"], "Customer": row["name"], "Priority": row["priority"].title(),
        "Status": db.STATUSES[row["status"]], "Alerts": row["alert_count"],
        "Last alert · SGT": base.sgt_text(row["last_alert"]),
    } for row in queue], width="stretch", hide_index=True)
    selected = st.selectbox("Open case", list(by_id), format_func=lambda key: f"#{key} · {by_id[key]['name']}")
    case = by_id[selected]
    report, jobs = case_snapshot(case)
    priority = case["priority"]
    st.html(
        '<section class="drift-case-heading" aria-labelledby="current-case">'
        f'<div><p>Case #{escape(str(selected))} · {escape(db.STATUSES[case["status"]])}</p>'
        f'<h2 id="current-case">{escape(case["name"])}</h2></div>'
        f'<span class="drift-priority" data-priority="{escape(priority)}">{escape(priority.title())} priority</span>'
        '</section>'
    )
    if report:
        facts = report["payment_facts"]
        metric_row([("Incoming · 24h", money(facts["incoming_sgd"])),
                    ("Outgoing · 24h", money(facts["outgoing_sgd"])),
                    ("Net · 24h", money(facts["net_movement_sgd"]))])
    runs = {row["investigation_id"]: row for row in driftline_runs.case_runs(engine(), selected)}
    summary, evidence, ai, analyst = st.tabs(["Case brief", "Evidence & flows", "Tool trace", "Analyst review"])
    with summary:
        case_brief_panel(case, report, runs)
    with evidence:
        if report:
            payment_timeline(report)
            network(report)
            evidence_panel(case, report)
    with ai:
        base.table([{"Job": row["job_id"], "Rules": " · ".join(row["rule_ids"]),
                     "Cutoff · SGT": base.sgt_text(row["cutoff"]), "Outcome": row["status"] or "Pending"}
                    for row in jobs])
        if runs:
            choice = st.selectbox("Saved draft", list(runs), format_func=lambda key: f"#{key} · {runs[key]['status'].title()}")
            saved, trace = driftline_runs.run_detail(engine(), selected, choice)
            if saved["error_message"]:
                st.warning(markdown_literal(saved["error_message"]))
            show_trace(saved["final_report"] or {}, trace)
        elif jobs:
            st.info("The investigation has been queued. Refresh the queue to check for its result.")
    with analyst:
        base.analyst_review(engine(), case)


def show_trace(report, trace):
    planning = report.get("planning", {})
    if report.get("client") == "scripted-demo":
        st.caption("Draft source · Scripted investigator")
    if report.get("question"):
        st.caption(f"Investigation task · {report['question'].replace('_', ' ')}")
    stop = planning.get("stop_reason")
    if stop:
        st.text(f"Planning stopped · {stop.replace('_', ' ')}", width="stretch")
    for hint in planning.get("reminders", []):
        st.text(f"Reminder after turn {hint['after_turn']} · {hint['hint']}", width="stretch")
    steps = dict(enumerate(planning.get("steps", []), 1))
    for row in trace:
        name = row["tool_name"]
        with st.expander(f"{row['sequence']}. {markdown_literal(name)} · {row['status']}"):
            step = steps.get(row["sequence"], {})
            if step.get("preloaded"):
                st.caption("Loaded from the case before agent planning")
            elif step.get("turn") is not None:
                st.caption(f"Planning turn {step['turn']}")
            st.caption(f"Arguments · {row['elapsed_ms']} ms")
            st.json(row["arguments"], expanded=True)
            if row["evidence"] is not None:
                st.caption("Returned case evidence")
                st.json(row["evidence"], expanded=False)
            if row["error_message"]:
                st.text(row["error_message"], width="stretch")
    if report:
        with st.expander("Report validation and model turns"):
            st.json({key: report.get(key, []) for key in ("report_checks", "model_calls")}, expanded=False)


def show_follow_up(follow_up):
    st.text(follow_up["text"], width="stretch")
    if follow_up["source"] == "fallback":
        st.caption("Manual review · The investigation did not complete.")
        return
    st.caption("Recommendation derived from verified case evidence.")
    with st.expander("Evidence for this recommendation"):
        for ref in follow_up["references"]:
            field, value = ref["field"], ref["value"]
            if field.endswith("_sgd"):
                value = money(value)
            elif field.endswith("_percent"):
                value = f"{value:.2f}%"
            else:
                value = str(value)
            st.text(f"{ref['evidence_id']} · {field.replace('_', ' ')} · {value}", width="stretch")


def paired_investigations():
    from evaluation.paired_follow_up import paired_demo, run_fixture

    scripted = os.getenv("DRIFTLINE_NO_LLM") == "1"
    session_key = "follow_up_scripted_pair" if scripted else "follow_up_local_pair"
    st.subheader("Paired payout investigations")
    st.text("Each case begins with S$30,000 in receipts and S$27,000 in payouts.", width="stretch")
    if scripted:
        st.caption("Source · Scripted walkthrough")
    if st.button("Run paired investigations", type="primary", disabled=not scripted and not model_ready()):
        with st.spinner("Investigating both cases…"):
            st.session_state[session_key] = [
                (fixture.case_id, run_fixture(fixture, scripted=scripted)) for fixture in paired_demo()
            ]
    pairs = st.session_state.get(session_key)
    if not pairs:
        if not scripted and not model_ready():
            st.caption("Start the local Ollama model to run this comparison.")
        return
    for column, (case_id, result) in zip(st.columns(2), pairs):
        with column:
            with st.container(border=True):
                st.subheader(f"Case {case_id}")
                show_follow_up(result["report"]["follow_up"])
                if result["error"]:
                    st.caption(markdown_literal(result["error"]))
                rows = [
                    {"sequence": number, "error_message": step.get("error_message"), **step}
                    for number, step in enumerate(result["trace"], 1)
                ]
                for row in rows:
                    row.setdefault("evidence", None)
                with st.expander("Tool trace"):
                    show_trace(result["report"], rows)


def rate(value):
    if not value["denominator"]:
        return "Undefined"
    return f"{value['numerator']}/{value['denominator']} · {value['value']:.1%}"


def evaluation():
    paired_investigations()
    st.divider()
    summary = json.loads((ARCHIVE / "summary.json").read_text(encoding="utf-8"))
    workload = json.loads((ARCHIVE / "workload_summary.json").read_text(encoding="utf-8"))
    detection = summary["detection"]
    combined = detection["comparisons"]["combined"]
    st.caption("Archived held-out evaluation · Synthetic payments")
    metric_row([("Snapshots reviewed", detection["snapshots"]), ("Flagged by rules", detection["flags"]),
                ("Scripted positives found", rate(combined["recall"])),
                ("Legitimate cases flagged", rate(combined["false_positive_rate"]))])
    template = summary["investigations"]["sql_template"]
    agent = summary["investigations"]["adaptive_agent"]
    with st.container(border=True, key="benchmark_findings"):
        st.subheader("Benchmark findings")
        st.write(
            f"The archived rules flagged {combined['fp']} of {combined['fp'] + combined['tn']} legitimate snapshots. "
            f"The adaptive model and SQL template each covered {rate(agent['fact_coverage'])} of reference facts. "
            f"Median time was {agent['latency']['warm']['median_ms'] / 1000:.3f} s for warm adaptive runs "
            f"and {template['latency']['no_model']['median_ms'] / 1000:.3f} s for SQL."
        )
    st.subheader("Investigation comparison")
    names = {"sql_template": "SQL template", "fixed_summary": "Fixed AI", "adaptive_agent": "Adaptive AI"}
    figure = go.Figure()
    for key, label, color in (("completion", "Completed reports", COBALT),
                              ("fact_coverage", "Reference facts covered", SLATE)):
        values = [summary["investigations"][mode][key] for mode in names]
        figure.add_bar(x=list(names.values()), y=[r["value"] for r in values], name=label, marker_color=color,
                       customdata=[rate(r) for r in values], hovertemplate="%{x}<br>%{customdata}<extra></extra>")
    figure.update_yaxes(tickformat=".0%", range=[0, 1.1])
    figure.update_layout(barmode="group", legend={"orientation": "h"})
    chart(figure, 290, "Share", "evaluation_chart")
    rows = []
    for mode, label in names.items():
        row = summary["investigations"][mode]
        latency = row["latency"]["no_model" if mode == "sql_template" else "warm"]
        rows.append({"Mode": label, "Completed": rate(row["completion"]),
                     "Facts covered": rate(row["fact_coverage"]), "Evidence support": rate(row["evidence_support"]),
                     "Lookups": row["totals"]["completed_lookups"],
                     "Median seconds": f"{latency['median_ms'] / 1000:.3f}"})
    base.table(rows)
    st.caption("AI medians are warm runs. Evidence support counts displayed observations. Fact coverage also counts omitted facts.")
    st.subheader("Workload and audit")
    st.write(f"The 90-day scan grouped **{workload['alerts']:,} raw alerts** into **{workload['customer_day_cases']} customer-day cases**.")
    st.download_button("Download evidence audit", (ARCHIVE / "audit.md").read_bytes(),
                       file_name="driftline_evidence_audit.md", mime="text/markdown")


def workspace_navigation():
    def select(page):
        st.session_state["workspace_page"] = page

    lab_only = os.getenv("DRIFTLINE_LAB_ONLY") == "1"
    default = "Rule Optimisation" if lab_only else os.getenv("DRIFTLINE_START_PAGE", "Overview")
    page = st.session_state.get("workspace_page", default)
    navigation = NAVIGATION[:1] if lab_only else NAVIGATION
    with st.sidebar:
        st.html(f'<div class="drift-brand"><img src="{wordmark()}" alt="driftline"></div>')
        with st.container(key="workspace_navigation"):
            st.html('<h2 class="drift-workspace-title">Workspace</h2>')
            for name, icon in navigation:
                st.button(name, icon=icon, width="stretch", key=f"nav_{name.lower()}",
                          type="primary" if name == page else "secondary", on_click=select, args=(name,))
    return page


def main():
    st.set_page_config(page_title="driftline", page_icon=str(ICON), layout="wide")
    st.html(f"<style>{stylesheet('workbench')}</style>")
    page = workspace_navigation()
    st.html(f'<header class="drift-page-heading"><h1>{page}</h1></header>')
    try:
        if page == "Rule Optimisation":
            from driftline.app.optimisation import render as optimisation

            optimisation(engine, model_ready)
        else:
            {"Overview": overview, "Payments": payments, "Cases": cases, "Evaluation": evaluation}[page]()
    except (SQLAlchemyError, KeyError, ValueError, OSError) as exc:
        st.error(f"The workspace could not load this view. {type(exc).__name__}")


if __name__ == "__main__":
    main()
