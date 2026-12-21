"""Local transaction monitoring dashboard for the driftline demo."""

from datetime import datetime
import os

import plotly.graph_objects as go
import streamlit as st
from sqlalchemy.exc import DBAPIError

import driftline.database as db
import driftline.investigation.runs as runs
from driftline.investigation.runner import CHECKS, HYPOTHESES, QUESTIONS, investigate as run_investigation
from driftline.investigation.tools import CaseTools, TOOLS, TOOL_SCHEMA
from driftline.investigation.checks import recipient_label


RULES = {
    "R1": "Incoming value spike",
    "R2": "Many incoming payers",
    "R3": "Receipts followed by payouts",
}
INK = "#147D73"
OUTGOING = "#B36A34"
RUN_MODES = {
    "sql_template": "SQL template",
    "fixed_summary": "Fixed AI summary",
    "adaptive_agent": "Adaptive AI investigation",
}
QUESTION_LABELS = {
    "baseline": "Compare with historical receipts",
    "recipients": "Check outgoing recipient history",
    "movement": "Explain the payment timing",
}
MISSING = {
    "invoice_or_payment_purpose": "Supporting invoices or a documented payment purpose",
    "recipient_relationship": "Commercial relationship with the outgoing recipients",
    "coverage": "Sufficient coverage for a reliable historical comparison",
}


@st.cache_resource
def database():
    return db.connect()


def at_sgt(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(db.SGT)


def sgt_text(value):
    return at_sgt(value).strftime("%d %b %Y, %H:%M")


def money(value, digits=2):
    sign = "−" if value < 0 else ""
    return f"{sign}S${abs(value):,.{digits}f}"


def table(rows):
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")


def chart(figure, height, y_title, key):
    figure.update_layout(
        height=height,
        margin={"l": 12, "r": 12, "t": 12, "b": 12},
        yaxis_title=y_title,
    )
    st.plotly_chart(figure, key=key, width="stretch", config={"displayModeBar": False})


def overview(engine):
    st.header("Overview")
    totals, activity, rules = db.overview(engine)
    for column, (label, key) in zip(st.columns(4), [
        ("Synthetic payments", "payments"), ("Cases", "cases"),
        ("Open cases", "open_cases"), ("Alerts", "alerts"),
    ]):
        column.metric(label, f"{totals[key]:,}", border=True)

    payments, alerts = st.columns([2, 1])
    with payments:
        st.subheader("Daily payments")
        if activity:
            figure = go.Figure(go.Scatter(
                x=[row["day"] for row in activity],
                y=[row["payments"] for row in activity],
                mode="lines", fill="tozeroy", line={"color": INK},
                hovertemplate="%{x|%d %b} · %{y:,} payments<extra></extra>",
            ))
            chart(figure, 275, "Payments", "daily_payments")
        else:
            st.info("Load the Day 2 synthetic payments to populate the chart.")
    with alerts:
        st.subheader("Alerts by rule")
        if rules:
            figure = go.Figure(go.Bar(
                x=[row["alerts"] for row in rules],
                y=[row["rule_id"] for row in rules],
                orientation="h", marker_color=INK,
                text=[row["alerts"] for row in rules],
                customdata=[RULES.get(row["rule_id"], row["rule_id"]) for row in rules],
                hovertemplate="%{customdata} · %{x:,} alerts<extra></extra>",
            ))
            figure.update_yaxes(autorange="reversed")
            figure.update_xaxes(dtick=1 if max(row["alerts"] for row in rules) <= 10 else None)
            chart(figure, 275, None, "alerts_by_rule")
        else:
            st.info("Run the Day 4 batch to populate the chart.")
    st.caption("Payment volume covers the loaded dataset. Alert counts reflect assessments already run.")


def open_case(case_id):
    st.session_state["selected_case"] = case_id
    st.session_state["view"] = "Investigation"


def queue(cases):
    st.header("Alert queue")
    priority_column, status_column = st.columns(2)
    with priority_column:
        priority = st.selectbox("Priority", ["all", "high", "medium", "standard"], format_func=str.title)
    with status_column:
        status = st.selectbox(
            "Case status", ["all", *db.STATUSES], format_func=lambda key: db.STATUSES.get(key, "All")
        )
    visible = {
        row["case_id"]: row for row in cases
        if priority in ("all", row["priority"]) and status in ("all", row["status"])
    }
    if not visible:
        st.info("No cases match these filters.")
        return
    table([{
        "Case": row["case_id"], "Customer": row["name"], "Case date · SGT": row["case_date"],
        "Priority": row["priority"].title(), "Status": db.STATUSES[row["status"]],
        "Alerts": row["alert_count"], "Last alert · SGT": sgt_text(row["last_alert"]),
    } for row in visible.values()])
    st.caption("Priority is high for three distinct rules, medium for two and standard for one.")
    selected = st.selectbox(
        "Case to investigate", list(visible),
        format_func=lambda case_id: f"#{case_id} · {visible[case_id]['name']}",
    )
    st.button("Open case", type="primary", on_click=open_case, args=(selected,))


def rule_summary(alert):
    metrics = alert["metrics"]
    match alert["rule_id"]:
        case "R1":
            return (
                f"{money(metrics['incoming_sgd'])} incoming in 24 hours against a "
                f"{money(metrics['baseline_average_daily_sgd'])} daily average over the preceding 30 days."
            )
        case "R2":
            return (
                f"{metrics['distinct_payers']} distinct payers sent "
                f"{money(metrics['incoming_sgd'])} within two hours."
            )
        case "R3":
            return (
                f"{money(metrics['first_hour_incoming_sgd'])} arrived in the first hour. "
                f"{money(metrics['second_hour_outgoing_sgd'])} went out in the next hour "
                f"({metrics['outgoing_incoming_ratio']:.0%} of the earlier receipts)."
            )
        case _:
            return metrics["reason_code"].replace("_", " ").capitalize()


def payment_timeline(report):
    preview = report["evidence_preview"]
    if not preview:
        return
    figure = go.Figure()
    for direction, color in [("incoming", INK), ("outgoing", OUTGOING)]:
        payments = [row for row in preview if row["direction"] == direction]
        figure.add_trace(go.Bar(
            x=[at_sgt(row["occurred_at"]).replace(tzinfo=None).isoformat() for row in payments],
            y=[row["amount"] if direction == "incoming" else -row["amount"] for row in payments],
            width=180_000, name=direction.title(), marker_color=color,
            customdata=[(row["transaction_id"], money(row["amount"])) for row in payments],
            hovertemplate="Payment #%{customdata[0]} · %{customdata[1]}<br>%{x|%d %b, %H:%M}<extra></extra>",
        ))
    cutoff = sgt_text(report["as_of"])
    st.subheader("Linked payment timeline")
    figure.update_layout(barmode="relative", legend={"orientation": "h"})
    figure.update_xaxes(title="Singapore time")
    chart(figure, 300, "SGD", "case_timeline")
    st.caption(f"First {len(preview)} of {report['evidence_count']} linked payments through {cutoff} SGT.")


def evidence(engine, case, report):
    st.subheader("Rule evidence")
    alerts = {alert["alert_id"]: alert for alert in report["alerts"]}
    alert_id = st.selectbox(
        "Alert", list(alerts),
        format_func=lambda key: (
            f"{alerts[key]['rule_id']} · {RULES.get(alerts[key]['rule_id'], alerts[key]['rule_id'])}"
            f" · {sgt_text(alerts[key]['evaluated_at'])}"
        ),
        key=f"alert_{case['case_id']}",
    )
    alert = alerts[alert_id]
    st.write(rule_summary(alert))
    st.caption(
        f"Window after {sgt_text(alert['window_start'])} through "
        f"{sgt_text(alert['window_end'])} SGT · rule version {alert['rule_version']}"
    )
    payments = db.alert_payments(engine, case["case_id"], alert_id, case["last_alert"])
    if payments:
        table([{
            "Payment ID": row["transaction_id"], "Time · SGT": sgt_text(row["occurred_at"]),
            "Direction": row["direction"].title(), "Counterparty": row["counterparty"],
            "Amount · SGD": float(row["amount"]),
        } for row in payments])
        st.caption(f"Showing {len(payments)} of {payments[0]['total_payments']} linked payments for this alert.")
    else:
        st.info("This alert has no stored payment links.")

    history = report["recipient_history"]
    with st.expander("Outgoing counterparty history", expanded=True):
        if history["preview"]:
            st.caption(
                f"Prior payments in the 30 days before the recent 24-hour window. "
                f"Showing {len(history['preview'])} of {history['recipient_count']} linked recipients."
            )
            if not history["full_window_observed"]:
                st.caption("Only part of that history window is covered by the available data.")
            table([{
                "Recipient": row["display_name"], "Prior payments": row["observed_prior_payments"],
                "Prior amount · SGD": row["observed_prior_total_sgd"],
                "Last observed · SGT": sgt_text(row["last_observed_at"]) if row["last_observed_at"] else "None observed",
            } for row in history["preview"]])
        else:
            st.caption("No outgoing counterparties are linked to these alerts.")


def analyst_review(engine, case):
    case_id = case["case_id"]
    history = db.review_history(engine, case_id)
    latest_id = history[0]["review_id"] if history else None
    version_key = f"review_version_{case_id}"
    expected_id = st.session_state.setdefault(version_key, case["latest_review_id"])

    st.subheader("Analyst review")
    notice = st.session_state.pop(f"saved_review_{case_id}", None)
    if notice is not None:
        st.success(f"Review #{notice} saved.")

    if latest_id != expected_id:
        st.warning("A newer review was saved. Reload to review the latest case status.")
        if st.button("Reload review form"):
            st.session_state.pop(version_key, None)
            st.rerun()
    else:
        with st.form(f"review_{case_id}_{expected_id}", enter_to_submit=False):
            cols = st.columns(2)
            assessment = cols[0].selectbox(
                "Assessment", list(db.ASSESSMENTS), format_func=db.ASSESSMENTS.get, index=None,
                placeholder="Choose an assessment",
            )
            statuses = list(db.STATUSES)
            status = cols[1].selectbox(
                "Case status after review", statuses, index=statuses.index(case["status"]),
                format_func=db.STATUSES.get,
            )
            notes = st.text_area("Review notes", max_chars=4000)
            submitted = st.form_submit_button("Save review", type="primary")
        if submitted:
            try:
                review_id = db.save_review(engine, case_id, assessment, status, notes, expected_id)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.pop(version_key, None)
                st.session_state[f"saved_review_{case_id}"] = review_id
                st.rerun()

    st.subheader("Review history")
    if history:
        table([{
            "Review": row["review_id"],
            "Saved · SGT": sgt_text(row["created_at"]),
            "Assessment": db.ASSESSMENTS.get(row["assessment"], row["assessment"]),
        } for row in history])
        with st.expander("Read review notes"):
            review = st.selectbox(
                "Saved review", [row["review_id"] for row in history], format_func=lambda key: f"Review #{key}"
            )
            st.text(next(row["notes"] for row in history if row["review_id"] == review))
    else:
        st.caption("No analyst reviews saved for this case.")


def evidence_value(field, value):
    if value is None:
        return "Unavailable"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if field.endswith("_sgd"):
        return money(value)
    if field.endswith("_percent"):
        return f"{value:,.2f}%"
    return str(value).replace("_", " ") if isinstance(value, str) and "_" in value else str(value)


def show_saved_investigation(engine, case_id, saved):
    run_id = saved["investigation_id"]
    row, trace = runs.run_detail(engine, case_id, run_id)
    status = saved["status"]
    if status == "running":
        st.info("This run is still in progress or the dashboard stopped before it finished.")
        return
    if row["error_message"]:
        st.warning(row["error_message"])
    report = row["final_report"]
    if not report:
        return
    elapsed = saved["elapsed_ms"] / 1000
    sql_queries = report["evidence_queries"]
    lookups = sum(item["status"] == "completed" for item in trace)
    st.caption(
        f"{QUESTION_LABELS[report['question']]} · {elapsed:.2f} s · {lookups} completed lookups · "
        f"{report['model_turns']} model turns · {sql_queries} additional SQL evidence queries · "
        f"{saved['input_tokens']:,} input / {saved['output_tokens']:,} output tokens"
    )
    if status == "completed":
        st.subheader("Checked observations")
        table([{
            "Observation": recipient_label(item, report["evidence"])
                           or item["field"].replace("_sgd", "").replace("_", " ").capitalize(),
            "Value": evidence_value(item["field"], item["value"]), "Evidence": item["evidence_id"],
        } for item in report["observations"]])
        for heading, key, labels in [
            ("Possible explanations", "possible_explanations", HYPOTHESES),
            ("Missing information to verify", "missing_information", MISSING),
            ("Suggested analyst checks", "suggested_checks", CHECKS),
        ]:
            if report[key]:
                st.subheader(heading)
                for item in dict.fromkeys(report[key]):
                    st.write(labels[item])
    else:
        st.caption("The Evidence tab is still available for manual review.")
    st.subheader("Tool trace")
    if trace:
        table([{
            "Step": item["sequence"], "Tool": item["tool_name"], "Status": item["status"],
            "Evidence": item["evidence"]["evidence_id"] if item["evidence"] else "—",
            "Time · ms": item["elapsed_ms"], "Error": item["error_message"] or "",
        } for item in trace])
    else:
        st.caption("No tool requests were recorded.")
    with st.expander("Inspect saved evidence"):
        st.json(report["evidence"], expanded=False)


def investigation_runner(engine, case, report):
    case_id = case["case_id"]
    st.subheader("Run investigation")
    st.caption("AI output is a review draft. The analyst review remains the source of the case decision.")
    first, second = st.columns(2)
    mode = first.selectbox("Mode", list(RUN_MODES), format_func=RUN_MODES.get)
    question = second.selectbox("Question", list(QUESTIONS), format_func=QUESTION_LABELS.get)
    if st.button("Run investigation", key=f"run_case_{case_id}", type="primary"):
        cutoff = case["last_alert"]
        try:
            tools = CaseTools(engine, report, cutoff, case_id=case_id)
        except ValueError as exc:
            st.error(str(exc))
            return
        run_id = runs.start_run(engine, case_id, cutoff, mode)
        with st.spinner("Retrieving case evidence and preparing the report…"):
            result = run_investigation(mode, question, tools, TOOL_SCHEMA, TOOLS)
            runs.finish_run(engine, run_id, result)
        st.session_state[f"new_run_{case_id}"] = run_id
        st.rerun()

    history = {row["investigation_id"]: row for row in runs.case_runs(engine, case_id)}
    if not history:
        return
    new_run = st.session_state.pop(f"new_run_{case_id}", None)
    choice_key = f"saved_runs_{case_id}"
    if new_run in history:
        st.session_state[choice_key] = new_run
    run_id = st.selectbox(
        "Saved runs", list(history), key=choice_key, format_func=lambda key: (
            f"#{key} · {RUN_MODES[history[key]['mode']]} · {history[key]['status'].title()} "
            f"· {sgt_text(history[key]['started_at'])} SGT"
        ),
    )
    show_saved_investigation(engine, case_id, history[run_id])


def investigate(engine, cases):
    if not cases:
        st.info("Run the Day 4 workflow to create a case, then refresh this page.")
        return
    by_id = {row["case_id"]: row for row in cases}
    if st.session_state.get("selected_case") not in by_id:
        st.session_state["selected_case"] = next(iter(by_id))
    case_id = st.selectbox(
        "Case", list(by_id), key="selected_case",
        format_func=lambda key: f"#{key} · {by_id[key]['name']}",
    )
    case = by_id[case_id]
    report = db.case_report(engine, case_id, case["last_alert"])
    if report is None or not report["alerts"]:
        st.info("No report is available at the latest saved alert time.")
        return

    st.header(case["name"])
    category = report["customer"]["business_category"].replace("_", " ").capitalize()
    st.caption(
        f"{category} · {case['priority'].title()} priority · {db.STATUSES[case['status']]} · "
        f"Evidence cutoff {sgt_text(report['as_of'])} SGT"
    )
    facts = report["payment_facts"]
    for column, (label, key) in zip(st.columns(3), [
        ("Incoming · 24h", "incoming_sgd"), ("Outgoing · 24h", "outgoing_sgd"),
        ("Net movement · 24h", "net_movement_sgd"),
    ]):
        column.metric(label, money(facts[key]), border=True)
    evidence_tab, report_tab, review_tab = st.tabs(["Evidence", "Investigation report", "Analyst review"])
    with evidence_tab:
        with st.expander("Customer profile"):
            st.text(report["customer"]["description"])
            st.caption(f"Data observed from {sgt_text(report['customer']['observed_from'])} SGT")
        payment_timeline(report)
        evidence(engine, case, report)
    with report_tab:
        investigation_runner(engine, case, report)
    with review_tab:
        analyst_review(engine, case)


def main():
    st.set_page_config(page_title="driftline", layout="wide")
    st.sidebar.title("driftline")
    st.sidebar.caption("Transaction monitoring · Synthetic data")
    page = st.sidebar.radio("Workspace", ["Overview", "Alert queue", "Investigation"], key="view")
    if "DRIFTLINE_DB_PASSWORD" not in os.environ:
        st.error("Start driftline with launch_driftline.py to sign in to your local database.")
        return
    try:
        engine = database()
        if page == "Overview":
            overview(engine)
        else:
            cases = db.case_queue(engine)
            if page == "Alert queue":
                queue(cases)
            else:
                investigate(engine, cases)
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None)
        st.error("PostgreSQL could not complete the request. Check the local service, sign-in and Day 4 setup.")
        if code:
            st.caption(f"PostgreSQL error code {code}")


if __name__ == "__main__":
    main()
