"""Compose a readable case brief with evidence-scoped recommendations."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html import escape

from driftline.app.brand import report_styles, wordmark
from driftline.app.ui_format import money

SGT = timezone(timedelta(hours=8))


def sgt(value):
    return datetime.fromisoformat(value).astimezone(SGT).strftime("%d %b %Y, %H:%M SGT")


def describe(alert):
    m = alert["metrics"]
    rule = alert["rule_id"]
    if rule == "R1":
        return (f"{money(m['incoming_sgd'])} arrived in 24 hours, compared with a "
                f"{money(m['baseline_average_daily_sgd'])} historical daily average.")
    if rule == "R2":
        return f"{m['distinct_payers']} distinct payer accounts sent {money(m['incoming_sgd'])} within two hours."
    if rule == "R3":
        return (f"{money(m['first_hour_incoming_sgd'])} arrived in the first hour. "
                f"{money(m['second_hour_outgoing_sgd'])} went out in the following hour "
                f"({Decimal(str(m['outgoing_incoming_ratio'])) * 100:.1f}% of the earlier incoming amount).")
    return "The rule triggered at this assessment cutoff."


def display_field(field, value):
    if value is None:
        return "Unavailable"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if field.endswith("_sgd"):
        return money(value)
    if field.endswith("_percent"):
        return f"{value:.1f}%"
    return str(value).replace("_", " ")


def brief(case_report, draft=None, run_id=None, status=None):
    alerts = {alert["rule_id"]: alert for alert in case_report["alerts"]}
    alert_refs = {rule: f"ALERT-{alert['alert_id']}" for rule, alert in alerts.items()}
    facts = case_report["payment_facts"]
    observations = [{"reference": alert_refs[rule], "text": describe(alert)}
                    for rule, alert in sorted(alerts.items())]
    if observations:
        summary = (f"{case_report['customer']['name']} triggered {len(alerts)} "
                   f"{'rule' if len(alerts) == 1 else 'rules'} for review. "
                   f"The 24-hour window recorded {money(facts['incoming_sgd'])} incoming and "
                   f"{money(facts['outgoing_sgd'])} outgoing.")
    else:
        summary = "The selected cutoff has no saved alert evidence."

    model_findings, grounded_ids = [], set()
    same_scope = bool(draft and draft.get("case_id") == case_report["case_id"]
                      and draft.get("as_of")
                      and datetime.fromisoformat(draft["as_of"]) == datetime.fromisoformat(case_report["as_of"]))
    if status == "completed" and same_scope:
        for finding in draft.get("observations", []):
            source = draft.get("evidence", {}).get(finding["evidence_id"], {})
            field = finding["field"]
            data = source.get("facts", {})
            if (source.get("case_id") != case_report["case_id"] or not source.get("as_of")
                    or datetime.fromisoformat(source["as_of"]) != datetime.fromisoformat(case_report["as_of"])
                    or field not in data or data[field] != finding["value"]
                    or isinstance(data[field], bool) != isinstance(finding["value"], bool)):
                continue
            grounded_ids.add(finding["evidence_id"])
            model_findings.append({
                "reference": f"RUN-{run_id}/{finding['evidence_id']}",
                "text": f"{field.replace('_sgd', '').replace('_', ' ').capitalize()} · {display_field(field, data[field])}",
            })

    checks = []
    if "R3" in alerts:
        checks.append(("Reconcile the receipts and payouts",
                       "Review the two alert windows and request the payment references or invoices needed to establish whether these transfers are commercially related.",
                       alert_refs["R3"], "The rule establishes timing. The commercial relationship is unverified."))
    history = case_report["recipient_history"]
    if history["preview"]:
        recipient = history["preview"][0]
        references = [
            row["transaction_id"] for row in case_report["evidence_preview"]
            if row["direction"] == "outgoing" and row["counterparty_id"] == recipient["account_id"]
        ]
        if references:
            checks.append(("Verify the linked recipient",
                           f"Confirm the stated relationship and payment purpose for account {recipient['account_id']}.",
                           f"TXN-{references[0]}", "The payment identifies the recipient. Its commercial role requires confirmation."))
    if "R2" in alerts:
        checks.append(("Verify the incoming payer activity",
                       "Compare the linked payer IDs with the customer’s expected collection channels and request documentation for unexplained receipts.",
                       alert_refs["R2"], "The alert counts payer accounts. The reason for the concentration is unverified."))
    if "R1" in alerts:
        checks.append(("Explain the increase in incoming payments",
                       "Request a sales or settlement reconciliation for the flagged 24-hour window and compare it with the recorded historic daily average.",
                       alert_refs["R1"], "The baseline comparison quantifies the change. The business explanation requires evidence."))
    if "HISTORY" in grounded_ids and draft["evidence"]["HISTORY"]["facts"].get("baseline_available") is False:
        checks.append(("Request the missing account history", "Obtain enough prior transaction history to assess the baseline.",
                       f"RUN-{run_id}/HISTORY", "The retrieved history cannot support the historical comparison."))
    return summary, observations, model_findings, checks


def counterparty_flows(report):
    groups = defaultdict(lambda: Decimal(0))
    for row in report["evidence_preview"]:
        if row["direction"] in {"incoming", "outgoing"}:
            groups[(row["direction"], row["counterparty_id"], row["counterparty_name"])] += Decimal(str(row["amount"]))
    return groups


def export_html(report, summary, observations, ai, checks):
    def list_items(items):
        return "".join(f"<li>{escape(item['text'])} <code>{escape(item['reference'])}</code></li>" for item in items)

    next_steps = "".join(f"<li><strong>{escape(title)}</strong><p>{escape(action)}</p><small>"
                         f"<code>{escape(ref)}</code> · {escape(reason)}</small></li>" for title, action, ref, reason in checks)
    payments = "".join(f"<li><code>TXN-{row['transaction_id']}</code> · {escape(row['counterparty_name'])} · "
                       f"{row['direction'].title()} · <span class=\"figure\">{money(row['amount'])}</span></li>"
                       for row in report["evidence_preview"])
    customer = escape(report["customer"]["name"])
    preview = len(report["evidence_preview"])
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>driftline · Case {report['case_id']}</title>
<style>{report_styles()}</style>
</head>
<body>
<main>
<header>
  <img class="brand" src="{wordmark()}" alt="driftline">
  <img class="brand-print" src="{wordmark(dark=False)}" alt="driftline">
  <h1>Investigation brief · Case #{report['case_id']}</h1>
  <p>{customer} · <time datetime="{escape(report['as_of'])}">{sgt(report['as_of'])}</time></p>
</header>
<section><h2>Case summary</h2><p>{escape(summary)}</p></section>
<section><h2>Checked observations</h2><ul>{list_items(observations + ai)}</ul></section>
<section><h2>Recommended next steps</h2><ol>{next_steps}</ol></section>
<section><h2>Linked payment references</h2>
  <p>Showing {preview} of {report.get('evidence_count', preview)}.</p><ul>{payments}</ul>
</section>
<footer>Prepared for analyst review. Payment timing and rule matches require commercial context.</footer>
</main>
</body>
</html>"""
