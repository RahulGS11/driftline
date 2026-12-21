"""Run report and investigation regression tests with scripted model responses."""

from datetime import datetime, timedelta
import json
from types import SimpleNamespace
import unittest

from pydantic import ValidationError

from driftline.investigation.runner import Draft, Incomplete, checked_observations, draft_schema, investigate
from driftline.investigation.checks import available_groups, coverage_groups, fact_catalog, recipient_label, validate_scope


CUTOFF = datetime.fromisoformat("2026-11-06T11:00:00+08:00")


def item(key, **facts):
    return {"case_id": 1, "as_of": CUTOFF.isoformat(), "evidence_id": key, "facts": facts}


def payload(*fact_ids):
    return {
        "observations": list(fact_ids),
        "possible_explanations": ["scheduled_settlement", "scheduled_settlement"],
        "missing_information": [], "suggested_checks": ["invoices", "invoices"],
    }


def response(name=None, arguments=None, content=""):
    calls = [SimpleNamespace(function=SimpleNamespace(name=name, arguments=arguments or {}))] if name else []
    return SimpleNamespace(
        message=SimpleNamespace(tool_calls=calls, content=content),
        done_reason="stop", prompt_eval_count=100, eval_count=30,
    )


class RecipientTools:
    case_id = 1
    cutoff = CUTOFF
    sql_queries = 0

    def seed(self):
        return item("PAYMENTS", incoming_sgd=120000, outgoing_sgd=108000)

    def recipient_ids(self):
        return [267, 292]

    def run(self, name, args):
        if name != "get_counterparty_history" or args.get("account_id") not in self.recipient_ids():
            raise ValueError("Outside permitted scope")
        account_id = args["account_id"]
        return item(f"RECIPIENT-{account_id}", recipient_1_account_id=account_id,
                    recipient_1_prior_payments=4 if account_id == 267 else 3)


class Day7Tests(unittest.TestCase):
    def observations(self, evidence, groups, *references):
        catalog, required_ids = fact_catalog(evidence, groups)
        lookup = {(ref["evidence_id"], ref["field"]): fact_id for fact_id, ref in catalog.items()}
        draft = Draft.model_validate(payload(*(lookup.get(ref, "F999") for ref in references)))
        return checked_observations(draft, evidence, catalog, required_ids)

    def test_scope_accepts_equivalent_timezone(self):
        evidence = item("HISTORY")
        evidence["as_of"] = "2026-11-06T03:00:00+00:00"
        validate_scope(evidence, 1, CUTOFF)

    def test_scope_rejects_wrong_case_and_future_cutoff(self):
        wrong_case = {**item("HISTORY"), "case_id": 2}
        future = {**item("HISTORY"), "as_of": (CUTOFF + timedelta(minutes=1)).isoformat()}
        for invalid in (wrong_case, future):
            with self.subTest(evidence=invalid), self.assertRaises(ValueError):
                validate_scope(invalid, 1, CUTOFF)

    def test_baseline_requires_both_sides(self):
        evidence = {
            "PAYMENTS": item("PAYMENTS", incoming_sgd=120000),
            "HISTORY": item("HISTORY", baseline_available=True, baseline_average_daily_sgd=2791.48),
        }
        groups = coverage_groups("baseline", evidence, [])
        with self.assertRaisesRegex(Incomplete, "recent incoming"):
            self.observations(evidence, groups, ("HISTORY", "baseline_average_daily_sgd"))
        rows = self.observations(evidence, groups, ("PAYMENTS", "incoming_sgd"),
                                 ("HISTORY", "baseline_average_daily_sgd"))
        values = [row["value"] for row in rows]
        self.assertEqual(values, [120000, 2791.48])

    def test_missing_baseline_requires_reason(self):
        evidence = {
            "PAYMENTS": item("PAYMENTS", incoming_sgd=120000),
            "HISTORY": item("HISTORY", baseline_available=False, baseline_status="insufficient_history",
                            baseline_average_daily_sgd=None),
        }
        groups = coverage_groups("baseline", evidence, [])
        with self.assertRaisesRegex(Incomplete, "reason"):
            self.observations(evidence, groups, ("PAYMENTS", "incoming_sgd"), ("HISTORY", "baseline_average_daily_sgd"))
        valid = self.observations(evidence, groups, ("PAYMENTS", "incoming_sgd"), ("HISTORY", "baseline_status"))
        self.assertEqual(valid[1]["value"], "insufficient_history")

    def test_unfounded_numbers_in_model_output_are_rejected(self):
        data = payload("F1")
        data["observations"][0] = 12000
        with self.assertRaises(ValidationError):
            Draft.model_validate(data)

    def test_unknown_reference_is_rejected(self):
        with self.assertRaisesRegex(Incomplete, "unavailable"):
            self.observations({}, [], ("MISSING", "incoming_sgd"))

    def test_no_linked_recipients_requires_zero_count_evidence(self):
        evidence = {"RECIPIENTS": item("RECIPIENTS", linked_recipient_count=0)}
        groups = available_groups(coverage_groups("recipients", evidence, []), evidence)
        rows = self.observations(evidence, groups, ("RECIPIENTS", "linked_recipient_count"))
        self.assertEqual(rows[0]["value"], 0)

    def test_recipient_label_preserves_account_identity(self):
        evidence = {"RECIPIENT-267": RecipientTools().run("get_counterparty_history", {"account_id": 267})}
        reference = {"evidence_id": "RECIPIENT-267", "field": "recipient_1_prior_payments"}
        self.assertEqual(recipient_label(reference, evidence), "Account 267 · observed prior payments")

    def test_adaptive_recipient_coverage_and_deduplication(self):
        replies = iter([
            response("get_counterparty_history", {"account_id": 267}), response(),
            response("get_counterparty_history", {"account_id": 292}), response(),
            response(content=json.dumps(payload("F1"))),
            response(content=json.dumps(payload("F1", "F2"))),
        ])
        result = investigate("adaptive_agent", "recipients", RecipientTools(), [], [],
                             client_factory=lambda _: SimpleNamespace(chat=lambda **_: next(replies)))
        self.assertEqual(result["status"], "completed")
        self.assertEqual([row["value"] for row in result["report"]["observations"]], [4, 3])
        self.assertEqual(result["report"]["suggested_checks"], ["invoices"])
        self.assertEqual(result["report"]["possible_explanations"], ["scheduled_settlement"])
        self.assertFalse(result["report"]["report_checks"][0]["evidence_valid"])
        self.assertTrue(result["report"]["report_checks"][1]["evidence_valid"])

    def test_movement_requires_both_window_amounts(self):
        evidence = {
            "PAYMENTS": item("PAYMENTS", incoming_sgd=93000, outgoing_sgd=76000),
            "MOVEMENT": item("MOVEMENT", first_hour_incoming_sgd=80000, second_hour_outgoing_sgd=70000),
        }
        groups = coverage_groups("movement", evidence, [])
        with self.assertRaisesRegex(Incomplete, "second-hour outgoing"):
            self.observations(evidence, groups, ("MOVEMENT", "first_hour_incoming_sgd"), ("PAYMENTS", "outgoing_sgd"))
        rows = self.observations(evidence, groups, ("MOVEMENT", "first_hour_incoming_sgd"),
                                 ("MOVEMENT", "second_hour_outgoing_sgd"))
        self.assertEqual([row["value"] for row in rows], [80000, 70000])

    def test_model_schema_only_lists_facts_already_retrieved(self):
        evidence = {"PAYMENTS": item("PAYMENTS", incoming_sgd=120000)}
        catalog, _ = fact_catalog(evidence, [])
        self.assertEqual(draft_schema(catalog)["properties"]["observations"]["items"]["enum"], ["F1"])
        with self.assertRaisesRegex(Incomplete, "duplicate"):
            checked_observations(Draft.model_validate(payload("F1", "F1")), evidence, catalog, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
