"""Evidence contract for the next analyst action on a payout alert."""

from driftline.investigation.tasks import discovered_recipients

TASK = "payout_follow_up"
PROMPT = "payout-follow-up-v3"
CADENCE_TOOL = "get_recipient_payment_cadence"
SHARE_TOOL = "get_recipient_payout_share"
QUESTION = (
    "Gather evidence for an analyst follow-up. The movement figures are already supplied. "
    "Find the largest linked outgoing recipient and inspect its prior payments. "
    "For a fully covered window with at least three prior payments, check payment cadence. "
    "If there are no prior payments in a fully covered window, measure the recipient’s share of outgoing value. "
    "For incomplete history, request more records. Never infer a commercial purpose."
)
ACTIONS = {
    "reconcile_schedule": "Reconcile the payout with the recipient’s observed payment schedule and supporting records.",
    "request_payout_documentation": "Request the invoice or settlement record for the payout to this recipient.",
    "obtain_history": "Obtain the missing payment history before interpreting the recipient’s prior activity.",
    "review_prior_payments": "Review the individual prior payments and supporting records before assuming a regular schedule.",
}
FALLBACK = "Review the outgoing transfer records and confirm the recipient and payment purpose."


def primary_recipient(evidence):
    recipients = discovered_recipients(evidence)
    return recipients[0] if recipients else None


def follow_up_groups(evidence):
    account = primary_recipient(evidence)
    return [
        ("first-hour incoming amount", [("MOVEMENT", "first_hour_incoming_sgd")]),
        ("second-hour outgoing amount", [("MOVEMENT", "second_hour_outgoing_sgd")]),
        ("outgoing payment count", [("TX-OUTGOING", "observed_payment_count")]),
        ("prior payments to the largest linked recipient",
         [(f"RECIPIENT-{account}", "recipient_1_prior_payments")] if account is not None else []),
    ]


def action_from_evidence(evidence):
    """Return an admissible action and facts, or None when a lookup is still needed."""
    account = primary_recipient(evidence)
    if account is None:
        return None
    source = f"RECIPIENT-{account}"
    history = evidence.get(source, {}).get("facts", {})
    count = history.get("recipient_1_prior_payments")
    covered = history.get("full_history_window_observed")
    if history.get("recipient_1_account_id") != account or type(count) is not int or count < 0:
        return None

    refs = [(source, "recipient_1_account_id"), (source, "recipient_1_prior_payments")]
    if covered is False:
        return "obtain_history", [*refs, (source, "full_history_window_observed")]
    if covered is not True:
        return None
    if count == 0:
        share_id = f"PAYOUT-SHARE-{account}"
        facts = evidence.get(share_id, {}).get("facts", {})
        amount, share = facts.get("recipient_outgoing_sgd"), facts.get("outgoing_share_percent")
        if facts.get("account_id") != account or amount is None or amount <= 0 or share is None:
            return None
        return "request_payout_documentation", [
            *refs, (source, "full_history_window_observed"), (share_id, "recipient_outgoing_sgd"),
            (share_id, "outgoing_share_percent"),
        ]
    if count < 3:
        return "review_prior_payments", refs
    cadence_id = f"CADENCE-{account}"
    cadence = evidence.get(cadence_id, {}).get("facts", {})
    weekly = cadence.get("weekly_cadence_observed")
    if cadence.get("account_id") != account or type(weekly) is not bool:
        return None
    return (
        "reconcile_schedule" if weekly else "review_prior_payments",
        [*refs, (cadence_id, "weekly_cadence_observed"), (cadence_id, "prior_intervals_days")],
    )


def rules_routed_branch(evidence):
    """A cheaper deterministic control using the same observed recipient history."""
    account = primary_recipient(evidence)
    history = evidence.get(f"RECIPIENT-{account}", {}).get("facts", {})
    if history.get("full_history_window_observed") is not True:
        return None
    count = history.get("recipient_1_prior_payments")
    if count == 0:
        return SHARE_TOOL
    return CADENCE_TOOL if type(count) is int and count >= 3 else None


def grounded_follow_up(evidence):
    """Render one recommendation from the validated recipient evidence."""
    accepted = action_from_evidence(evidence)
    if accepted is None:
        raise ValueError("The available recipient evidence does not support a next action.")
    action, references = accepted
    return {
        "action": action, "text": ACTIONS[action], "source": "checked",
        "account_id": primary_recipient(evidence),
        "references": [
            {"evidence_id": evidence_id, "field": field, "value": evidence[evidence_id]["facts"][field]}
            for evidence_id, field in references
        ],
    }


def payout_planning_tools(evidence):
    if "TX-OUTGOING" not in evidence:
        return {"get_transaction_history"}
    account = primary_recipient(evidence)
    if account is None:
        return set()
    if f"RECIPIENT-{account}" not in evidence:
        return {"get_counterparty_history"}
    return {CADENCE_TOOL, SHARE_TOOL}


def validate_follow_up_call(name, arguments, evidence, prior_turn_evidence):
    """Branch tools need recipient history returned on an earlier turn."""
    if name not in {"get_counterparty_history", CADENCE_TOOL, SHARE_TOOL}:
        return
    account = primary_recipient(evidence)
    if account is None or arguments.get("account_id") != account:
        raise ValueError("Use the largest linked recipient ID discovered in the outgoing history.")
    prerequisite = "TX-OUTGOING" if name == "get_counterparty_history" else f"RECIPIENT-{account}"
    if prerequisite not in prior_turn_evidence:
        raise ValueError("Retrieve the prerequisite evidence on an earlier planning turn.")
