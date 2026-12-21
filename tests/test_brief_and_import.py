"""Offline regression checks for evidence briefs and mapped exports."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
import sys
import unittest

from driftline.app.case_brief import brief, counterparty_flows, export_html

from driftline.ingest.mapping import clean_suggestions, normalize, read_export, suggest_aliases


class MappedImports(unittest.TestCase):
    def map(self, rows, mapping, layout="transfers", **kwargs):
        options = dict(registered={100, 201, 301}, aliases={"AC-1": 100, "CP-1": 301},
                       timezone_name="Singapore time (UTC+08:00)", date_format="ISO 8601",
                       default_currency="SGD", prefix="")
        return normalize(rows, mapping, layout, **{**options, **kwargs})

    def test_renamed_semicolon_csv_with_queued_status_is_not_written(self):
        payload = (
            b"Transaction Ref;Debtor Account;Creditor Account;Payment Amount;Posted At;CCY;Posting Status\n"
            b"AB1;201;100;1,500.00;2026-11-06T09:10:00;SGD;BOOKED\n"
            b"AB2;201;100;100.00;2026-11-06T09:11:00;SGD;PENDING\n"
        )
        headers, rows = read_export("payments.csv", payload)
        accepted, rejected, skipped = self.map(rows, suggest_aliases(headers, "transfers"))
        self.assertEqual((len(accepted), len(rejected), len(skipped)), (1, 0, 1))
        self.assertEqual(accepted[0].amount, Decimal("1500.00"))
        self.assertEqual(accepted[0].occurred_at.isoformat(), "2026-11-06T01:10:00+00:00")

    def test_signed_statement_and_catalog_aliases(self):
        headers, rows = read_export("payments.tsv", (
            b"Reference\tAccount Number\tCounterparty Account\tAmount\tTimestamp\n"
            b"AB1\tAC-1\tCP-1\t-75.16\t2026-11-06T09:00:00\n"
            b"AB2\tAC-1\tCP-1\t100.01\t2026-11-06T10:00:00\n"
        ))
        payments, rejected, _ = self.map(rows, suggest_aliases(headers, "statement"), "statement", signed=True)
        self.assertEqual(rejected, [])
        self.assertEqual([(p.sender_account_id, p.receiver_account_id, p.amount) for p in payments],
                         [(100, 301, Decimal("75.16")), (301, 100, Decimal("100.01"))])

    def test_cannot_import_missing_counterparty_or_foreign_currency(self):
        headers, rows = read_export("payments.json", (
            b'[{"Reference":"X","From Account":201,"To Account":100,"Amount":21.24,'
            b'"Currency":"USD","Timestamp":"2026-11-06T11:00:00+08:00"},'
            b'{"Reference":"Y","From Account":201,"Amount":16.04,'
            b'"Currency":"SGD","Timestamp":"2026-11-06T11:00:00+08:00"}]'
        ))
        accepted, rejected, _ = self.map(rows, suggest_aliases(headers, "transfers"))
        self.assertEqual(accepted, [])
        self.assertEqual(len(rejected), 2)
        self.assertIn("SGD", rejected[0]["Reason"])

    def test_bad_model_suggestions_and_duplicate_json_keys(self):
        self.assertEqual(clean_suggestions({"amount": "Value", "occurred_at": "Value",
                                            "sender_account_id": "Unknown", "currency": "CCY"},
                                           ["Value", "CCY"], "transfers"), {"currency": "CCY"})
        with self.assertRaisesRegex(ValueError, "repeated key"):
            read_export("payments.json", b'[{"amount":2,"amount":3}]')

    def test_excel_date_only_needs_actual_time(self):
        from openpyxl import Workbook
        from datetime import datetime

        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Reference", "From Account", "To Account", "Value", "Timestamp"])
        sheet.append(["X", 201, 100, 1200.50, datetime(2026, 11, 6)])
        sheet["E2"].number_format = "yyyy-mm-dd"
        payload = BytesIO()
        workbook.save(payload)
        workbook.close()
        headers, rows = read_export("payments.xlsx", payload.getvalue())
        accepted, rejected, _ = self.map(rows, suggest_aliases(headers, "transfers"))
        self.assertEqual(accepted, [])
        self.assertIn("date alone", rejected[0]["Reason"])


class EvidenceBriefs(unittest.TestCase):
    def setUp(self):
        self.at = "2026-11-06T10:58:00+08:00"
        self.report = {
            "case_id": 2, "as_of": self.at, "customer": {"name": "Synthetic <Merchant>"},
            "payment_facts": {"incoming_sgd": 28000, "outgoing_sgd": 25200},
            "alerts": [{"rule_id": "R3", "alert_id": 11, "metrics": {
                "first_hour_incoming_sgd": 28000, "second_hour_outgoing_sgd": 25200, "outgoing_incoming_ratio": ".9"
            }}],
            "recipient_history": {"preview": [{"account_id": 301}]},
            "evidence_preview": [{"transaction_id": 19, "direction": "outgoing", "counterparty_id": 301,
                                  "counterparty_name": "Supplier", "amount": 25200}],
        }

    def test_tasks_anchor_to_actual_evidence(self):
        summary, facts, ai, tasks = brief(self.report)
        self.assertIn("28,000.00", summary)
        self.assertEqual([task[2] for task in tasks], ["ALERT-11", "TXN-19"])
        self.assertEqual(counterparty_flows(self.report)[("outgoing", 301, "Supplier")], Decimal(25200))
        self.assertIn("Synthetic &lt;Merchant&gt;", export_html(self.report, summary, facts, ai, tasks))

    def test_ai_finding_requires_scope_and_exact_value(self):
        finding = {"evidence_id": "MOVEMENT", "field": "second_hour_outgoing_sgd", "value": 25200}
        draft = {"case_id": 2, "as_of": self.at, "observations": [finding],
                 "evidence": {"MOVEMENT": {"case_id": 2, "as_of": self.at,
                                          "facts": {"second_hour_outgoing_sgd": 25200}}}}
        self.assertEqual(brief(self.report, draft, 7, "completed")[2][0]["reference"], "RUN-7/MOVEMENT")
        self.assertEqual(brief(self.report, {**draft, "case_id": 8}, 7, "completed")[2], [])
        self.assertEqual(brief(self.report, draft, 7, "incomplete")[2], [])
        finding["value"] = 1
        self.assertEqual(brief(self.report, draft, 7, "completed")[2], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
