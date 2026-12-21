"""Report coverage and presentation helpers shared by all investigation modes."""

from datetime import datetime
import re


def validate_scope(item, case_id, cutoff):
    timestamp = datetime.fromisoformat(item["as_of"])
    if timestamp.tzinfo is None or cutoff.tzinfo is None:
        raise ValueError("Evidence cutoffs must include a time zone.")
    if item["case_id"] != case_id or timestamp != cutoff:
        raise ValueError("The evidence belongs to a different case or cutoff.")


def recipient_id(reference, evidence):
    field = reference["field"]
    match = re.fullmatch(r"recipient_(\d+)_(account_id|prior_payments|prior_total_sgd)", field)
    if not match:
        return None
    return evidence.get(reference["evidence_id"], {}).get("facts", {}).get(
        f"recipient_{match[1]}_account_id"
    )


def recipient_label(reference, evidence):
    account_id = recipient_id(reference, evidence)
    if account_id is None:
        return None
    suffix = re.sub(r"recipient_\d+_", "", reference["field"])
    labels = {"account_id": "account ID", "prior_payments": "observed prior payments", "prior_total_sgd": "prior amount"}
    return f"Account {account_id} · {labels[suffix]}"


def coverage_groups(question, evidence, target_recipients):
    if question == "baseline":
        history = evidence.get("HISTORY", {}).get("facts", {})
        groups = [("recent incoming", [("PAYMENTS", "incoming_sgd")])]
        if history.get("baseline_available") is True:
            groups.append(("historical daily average", [("HISTORY", "baseline_average_daily_sgd")]))
        else:
            groups.append(("reason the baseline is unavailable", [("HISTORY", "baseline_status")] if history else []))
        return groups
    if question == "movement":
        return [
            ("first-hour incoming", [("MOVEMENT", "first_hour_incoming_sgd")]),
            ("second-hour outgoing", [("MOVEMENT", "second_hour_outgoing_sgd")]),
        ]
    if not target_recipients:
        return [("absence of linked outgoing recipients", [("RECIPIENTS", "linked_recipient_count")])]

    groups = []
    for account_id in target_recipients:
        refs = []
        for evidence_id, item in evidence.items():
            for field in item["facts"]:
                if field.endswith("_prior_payments") and recipient_id(
                    {"evidence_id": evidence_id, "field": field}, evidence
                ) == account_id:
                    refs.append((evidence_id, field))
        groups.append((f"observed prior payments for account {account_id}", refs))
    return groups


def available_groups(groups, evidence):
    return [
        (label, [(key, field) for key, field in refs if field in evidence.get(key, {}).get("facts", {})])
        for label, refs in groups
    ]


def preferred_references(groups):
    return [{"evidence_id": refs[0][0], "field": refs[0][1]} for _, refs in groups if refs]


def fact_catalog(evidence, groups):
    """Assign short IDs, starting with evidence required to answer the question."""
    required = [ref for _, refs in groups for ref in refs]
    available = [(key, field) for key, item in sorted(evidence.items()) for field in sorted(item["facts"])]
    catalog = {
        f"F{index}": {"evidence_id": key, "field": field}
        for index, (key, field) in enumerate(dict.fromkeys(required + available), start=1)
    }
    ids_by_ref = {(ref["evidence_id"], ref["field"]): fact_id for fact_id, ref in catalog.items()}
    required_ids = {label: [ids_by_ref[ref] for ref in refs] for label, refs in groups}
    return catalog, required_ids
