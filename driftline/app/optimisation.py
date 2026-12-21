"""Streamlit views for the synthetic monitoring-rule sandbox."""

import json
import os
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import URL, create_engine

from driftline.investigation.runner import MODEL, local_client
from driftline.optimisation import store
from driftline.optimisation.backtest import Backtest, RULES
from driftline.optimisation.fixtures import generate
from driftline.optimisation.investigate import run_investigation
from driftline.optimisation.policy import POLICY


@st.cache_resource
def lab_engine(url):
    engine = create_engine(url, pool_pre_ping=True)
    store.initialise(engine)
    return engine


def database(existing_engine):
    if url := os.getenv("DRIFTLINE_OPTIMISATION_URL"):
        return lab_engine(url)
    if os.getenv("DRIFTLINE_DB_PASSWORD") and os.getenv("DRIFTLINE_LAB_ONLY") != "1":
        return lab_engine(existing_engine().url)
    path = Path.home() / ".driftline" / "optimisation.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return lab_engine(URL.create("sqlite", database=str(path)))


def pct(value):
    return f"{value:.1%}" if value is not None else "—"


def comparison(rule, baseline, candidate):
    stats = {"alerts": "Reviews", "tp": "Detected episodes", "fp": "False positives",
             "fn": "Missed episodes", "precision": "Precision", "recall": "Recall",
             "false_positive_rate": "False-positive rate"}
    rows = []
    series = [("Current", baseline)]
    if candidate:
        series.append(("Candidate", candidate))
    for label, values in series:
        row = {"Version": label, "Parameters": rule.format(values["config"])}
        row.update({name: pct(values[key]) if key in ("precision", "recall", "false_positive_rate")
                    else values[key] for key, name in stats.items()})
        rows.append(row)
    st.dataframe(rows, hide_index=True, width="stretch")


def comparison_chart(baseline, candidate):
    labels = ["Reviews", "False positives", "Missed episodes"]
    keys = ("alerts", "fp", "fn")
    figure = go.Figure()
    for name, metrics, colour in (("Current", baseline, "#516880"),
                                   ("Candidate", candidate, "#346bea")):
        figure.add_bar(name=name, x=labels, y=[metrics[key] for key in keys], marker_color=colour)
    figure.update_layout(barmode="group", height=265, margin=dict(l=12, r=12, t=16, b=12),
                         yaxis_title="Account windows", legend=dict(orientation="h", y=1.12))
    st.plotly_chart(figure, width="stretch")


@st.cache_data(show_spinner=False)
def current_metrics(_engine, database_name, rule_id, lookback, threshold):
    dataset = generate(rule_id, "Validation")
    scored = Backtest(_engine, rule_id, dataset).score((lookback, threshold))
    return len(dataset.ledger), scored.metrics(), scored.segments()


def library(engine):
    search = st.text_input("Search rules", placeholder="Rule ID or name")
    rows = []
    for rule_id, rule in RULES.items():
        if search.strip().casefold() not in f"{rule_id} {rule.name}".casefold():
            continue
        current = store.history(engine, rule_id)[0]
        count, metrics, _ = current_metrics(engine, str(engine.url), rule_id,
                                             current["lookback"], current["threshold"])
        rows.append({"Rule": rule_id, "Name": rule.name, "Sandbox version": current["version"],
                     "Parameters": rule.format(metrics["config"]), "Transactions": count,
                     "Reviews": metrics["alerts"], "Precision": pct(metrics["precision"]),
                     "Recall": pct(metrics["recall"]), "False-positive rate": pct(metrics["false_positive_rate"])})
    st.dataframe(rows, width="stretch", hide_index=True)
    st.caption("Validation metrics use separate synthetic cohorts for each rule.")
    if rows:
        rule_id = st.selectbox("Inspect rule", [row["Rule"] for row in rows],
                               format_func=lambda key: f"{key} · {RULES[key].name}")
        rule = RULES[rule_id]
        st.write(rule.description)
        current = store.history(engine, rule_id)[0]
        _, _, segments = current_metrics(engine, str(engine.url), rule_id,
                                         current["lookback"], current["threshold"])
        st.subheader("Performance by segment")
        st.dataframe([dict(Segment=name, Windows=result["cases"], Reviews=result["alerts"],
                           Recall=pct(result["recall"]), **{"False positives": result["fp"]})
                      for name, result in segments.items()], hide_index=True, width="stretch")
        st.subheader("Version history")
        st.dataframe([{"Version": row["version"], "Parameters": rule.format((row["lookback"], row["threshold"])),
                       "Created (UTC)": row["created_at"], "Investigation": row["proposal_id"] or "Initial"}
                      for row in store.history(engine, rule_id)], hide_index=True, width="stretch")


def investigation_form(engine, ready):
    rule_id = st.selectbox("Monitoring rule", list(RULES),
                           format_func=lambda key: f"{key} · {RULES[key].name}")
    rule = RULES[rule_id]
    st.write(rule.description)
    version = store.history(engine, rule_id)[0]
    baseline = (version["lookback"], version["threshold"])
    st.caption(f"Sandbox v{version['version']} · {rule.format(baseline)}")
    st.caption(f"Fewer alert windows · Recall ≥ {POLICY['recall_floor']:.0%} · "
               f"Recall loss ≤ {100 * POLICY['max_recall_loss']:g} pp · "
               f"Precision gain ≥ {100 * POLICY['min_precision_gain']:g} pp")
    model_available = ready()
    with st.form("lab_investigation"):
        objective = st.text_area("Investigation objective", max_chars=500,
                                 value="Find the main sources of false positives and test ways to reduce review workload.")
        use_model = st.checkbox("Use local Ollama for tool selection", value=model_available,
                                disabled=not model_available)
        if not model_available:
            st.caption("Local Ollama model unavailable. Investigations use deterministic grid search.")
        submitted = st.form_submit_button("Run investigation", type="primary")
    if submitted:
        if not objective.strip():
            st.error("Enter an investigation objective.")
            return
        with st.spinner("Investigating validation results and verifying the candidate…"):
            client = local_client(25) if use_model else None
            report = run_investigation(engine, rule_id, baseline, objective, client=client, model=MODEL)
            st.session_state["lab_active_proposal"] = store.save(engine, rule_id, version["version"], report)

    rows = store.investigations(engine, rule_id)
    if rows:
        active = st.session_state.get("lab_active_proposal")
        selected = next((row for row in rows if row["id"] == active), rows[0])
        display_report(engine, selected)


def display_report(engine, row):
    rule = RULES[row["rule_id"]]
    report = row["report"]
    st.subheader(f"{row['rule_id']} investigation · {row['status']}")
    st.caption(f"{report['method']} · Baseline v{row['baseline_version']} · {row['created_at'][:19]} UTC")
    st.text(report["objective"])
    st.markdown("**Validation comparison**")
    comparison(rule, report["baseline"], report["candidate"])
    segment, segment_result = max(report["segments"].items(), key=lambda item: item[1]["fp"])
    if report["baseline"]["fp"]:
        st.write(f"{segment} accounted for **{segment_result['fp']} of "
                 f"{report['baseline']['fp']}** baseline false positives on validation.")
    held = report["held_out"]
    if held:
        st.markdown("**Held-out verification**")
        comparison(rule, held["baseline"], held["candidate"])
        comparison_chart(held["baseline"], held["candidate"])
        before, after = held["baseline"], held["candidate"]
        delta = after["alerts"] - before["alerts"]
        explanation = (f"The frozen candidate changed review volume by {delta:+d} windows "
                       f"and detected {after['tp']} of {after['tp'] + after['fn']} seeded episodes. "
                       f"Held-out recall was {pct(after['recall'])}.")
        if report["eligible"]:
            st.success(explanation + " It passed the sandbox approval criteria.")
        else:
            st.warning(explanation + " The candidate fell below the verification criteria.")
        if held.get("checks"):
            st.json(held["checks"])
        with st.expander("Held-out segment results and missed episodes"):
            st.json({key: held[key] for key in ("baseline_segments", "candidate_segments", "missed_examples")})
    else:
        st.info("None of the tested configurations passed all validation guardrails.")

    with st.expander("Investigation tool trace"):
        for number, step in enumerate(report["trace"], start=1):
            st.markdown(f"**{number}. {step['tool']}**")
            st.json({key: value for key, value in step.items() if key != "tool"})
    st.download_button("Download investigation audit", json.dumps(dict(row), indent=2),
                       file_name=f"driftline_{row['id'][:8]}_audit.json",
                       mime="application/json", key=f"download_{row['id']}")
    if row["status"] != "Pending":
        st.text(f"Reviewed by {row['reviewer']} · {row['decided_at'][:19]} UTC")
        st.text(row["decision_notes"])
        return
    current = store.history(engine, row["rule_id"])[0]
    block = store.approval_block(report)
    if block == "policy_changed":
        st.info("Run a fresh investigation to apply the current approval policy.")
    can_approve = row["eligible"] and not block and current["version"] == row["baseline_version"]
    options = ["Reject", "Approve sandbox version"] if can_approve else ["Reject"]
    with st.form(f"lab_review_{row['id']}"):
        decision = st.radio("Analyst decision", options, horizontal=True)
        reviewer = st.text_input("Reviewer", max_chars=80)
        notes = st.text_area("Decision notes", max_chars=1000)
        if st.form_submit_button("Record decision"):
            try:
                store.review(engine, row["id"], approved=decision != "Reject",
                             reviewer=reviewer, notes=notes)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.rerun()


def audit(engine):
    rows = store.investigations(engine)
    if not rows:
        st.info("Run an investigation to start the audit history.")
        return
    options = {row["id"]: row for row in rows}
    selected = st.selectbox("Investigation", list(options),
                            format_func=lambda key: (f"{options[key]['rule_id']} · "
                                                     f"{options[key]['created_at'][:19]} UTC · "
                                                     f"{options[key]['status']} · {key[:8]}"))
    display_report(engine, options[selected])


def render(existing_engine, model_ready):
    engine = database(existing_engine)
    database_name = "PostgreSQL" if engine.dialect.name == "postgresql" else "SQLite"
    st.caption(f"Synthetic transaction monitoring · {database_name} workspace")
    page = st.segmented_control("Rule workflow", ["Optimisation Lab", "Rule Library", "Audit"],
                                default="Optimisation Lab", label_visibility="collapsed")
    if page == "Rule Library":
        library(engine)
    elif page == "Audit":
        audit(engine)
    else:
        investigation_form(engine, model_ready)
