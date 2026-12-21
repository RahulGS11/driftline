"""Evidence requirements for the new interviews with the investigation agent."""

from driftline.investigation.checks import coverage_groups


def discovered_recipients(evidence):
    return evidence.get("TX-OUTGOING", {}).get("details", {}).get("linked_outgoing_recipient_ids", [])


def task_groups(question, evidence, linked_recipients):
    if question == "spike_context":
        return coverage_groups("baseline", evidence, linked_recipients) + [
            ("recorded business category", [("PROFILE", "business_category")]),
        ]
    if question == "multi_step":
        recipients = discovered_recipients(evidence)
        history = [] if not recipients else [(f"RECIPIENT-{recipients[0]}", "recipient_1_prior_payments")]
        return coverage_groups("movement", evidence, linked_recipients) + [
            ("recent outgoing transfers", [("TX-OUTGOING", "observed_payment_count")]),
            ("the most recent linked outgoing recipient's prior payments", history),
        ]
    return coverage_groups(question, evidence, linked_recipients)


def missing_evidence_prompt(gaps, version):
    if version == "day7-v2":
        return "Retrieve evidence if available for: " + ", ".join(gaps)
    # A reminder can describe what is missing. It must never furnish a target account ID.
    safe = ["linked recipient prior payments" if gap.startswith("observed prior payments for account ")
            else gap for gap in gaps]
    return "Retrieve evidence if available for: " + ", ".join(dict.fromkeys(safe))
