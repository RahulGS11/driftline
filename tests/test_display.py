"""Regression checks for literal prose and monetary presentation."""

from contextlib import contextmanager, nullcontext
from decimal import Decimal
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import patch

from driftline.app.case_brief import brief, export_html
from driftline.app.ui_format import markdown_literal, money, money_axis


AT = "2026-11-06T10:58:00+08:00"
REPORT = {
    "case_id": 1, "as_of": AT, "priority_at_cutoff": "high", "customer": {"name": "Office Supplies"},
    "payment_facts": {"incoming_sgd": 28000, "outgoing_sgd": 25200},
    "alerts": [
        {"rule_id": "R1", "alert_id": 11, "rule_version": "v1", "evaluated_at": AT, "window_start": AT,
         "window_end": AT, "metrics": {"incoming_sgd": 28000, "baseline_average_daily_sgd": 500}},
        {"rule_id": "R3", "alert_id": 12, "rule_version": "v1", "evaluated_at": AT, "window_start": AT,
         "window_end": AT, "metrics": {"first_hour_incoming_sgd": 28000, "second_hour_outgoing_sgd": 25200,
                                        "outgoing_incoming_ratio": "0.9"}},
    ],
    "recipient_history": {"preview": [], "recipient_count": 0, "full_window_observed": True},
    "evidence_preview": [{"transaction_id": 19, "direction": "outgoing", "counterparty_id": 301,
                          "counterparty_name": "Supplier", "amount": 25200}],
    "evidence_count": 1,
}


class DisplayTests(unittest.TestCase):
    def test_money_is_grouped_and_preserves_database_cents(self):
        self.assertEqual(money(Decimal("9999999999999999.99")), "S$9,999,999,999,999,999.99")
        self.assertEqual(money(Decimal("-12.50")), "−S$12.50")
        self.assertEqual(money(0), "S$0.00")
        self.assertEqual(money_axis(28000), "SGD 28,000.00")

    def test_markdown_values_escape_each_dollar_sign(self):
        value = "S$28,000.00 against S$500.00 for ACC_01"
        self.assertEqual(markdown_literal(value), r"S\$28,000.00 against S\$500.00 for ACC\_01")

    def test_export_dollars_remain_literal_html(self):
        output = export_html(REPORT, *brief(REPORT))
        self.assertIn("S$28,000.00 arrived in 24 hours, compared with a S$500.00", output)
        self.assertIn("S$25,200.00 went out", output)
        self.assertNotIn(r"S\$", output)

    @contextmanager
    def workbench(self):
        plain, markup, values, tables, captions = [], [], [], [], []
        streamlit = ModuleType("streamlit")
        streamlit.cache_resource = lambda fn: fn
        streamlit.cache_data = lambda **_: lambda fn: fn
        streamlit.fragment = lambda **_: lambda fn: fn
        streamlit.selectbox = lambda label, ids, **kwargs: ids[0]
        streamlit.container = streamlit.expander = lambda *args, **kwargs: nullcontext()
        streamlit.text = lambda content, **_: plain.append(content)
        streamlit.markdown = lambda content, **_: markup.append(content)
        streamlit.dataframe = lambda rows, **_: tables.extend(rows)
        streamlit.column_config = NS(TextColumn=lambda **kw: kw)
        streamlit.columns = lambda n: [NS(metric=lambda label, amount, **kwargs: values.append(amount)) for _ in range(n)]
        streamlit.caption = lambda content, **_: captions.append(content)
        for name in ("subheader", "info", "download_button"):
            setattr(streamlit, name, lambda *a, **kw: None)
        plotly = ModuleType("plotly")
        chart = ModuleType("plotly.graph_objects")
        plotly.graph_objects = chart
        modules = {
            "streamlit": streamlit, "plotly": plotly, "plotly.graph_objects": chart,
            "sqlalchemy": NS(text=lambda query: query), "sqlalchemy.exc": NS(SQLAlchemyError=RuntimeError),
            "driftline.investigation.runner": NS(HOST="http://127.0.0.1:11434", MODEL="local"),
            "driftline.app.components": NS(table=lambda rows: tables.extend(rows), RULES={}, sgt_text=lambda _: "10:58"),
            "driftline.app.import_view": NS(import_section=lambda *args: None), "driftline.ingest.database": NS(connect=lambda _: None,
                                                                               ingest_group=lambda *args: None),
            "driftline.investigation.worker": NS(process_next=lambda _: False), "driftline.investigation.runs": NS(),
            "driftline.database": NS(alert_payments=lambda *args: [
                {"transaction_id": 2, "direction": "outgoing", "counterparty": "Supplier", "occurred_at": AT,
                 "amount": Decimal("25200.10"), "total_payments": 1},
            ]),
        }
        with patch.dict(sys.modules, modules):
            import driftline.app.workbench as app
            app.engine = lambda: None
            yield app, streamlit, plain, markup, values, tables, captions

    def test_streamlit_case_and_evidence_send_amount_prose_through_plain_text(self):
        with self.workbench() as (app, _, plain, markup, values, tables, _):
            case = {"case_id": 1, "last_alert": AT}
            app.case_brief_panel(case, REPORT, {})
            app.evidence_panel(case, REPORT)
            app.metric_row([("Incoming", money(28000))])
        self.assertTrue(any("S$28,000.00 incoming and S$25,200.00 outgoing" in line for line in plain))
        self.assertTrue(any("S$28,000.00 arrived in 24 hours, compared with a S$500.00" in line for line in plain))
        self.assertTrue(any("S$28,000.00 arrived in the first hour" in line for line in plain))
        self.assertTrue(all("S$" not in line for line in markup))
        self.assertEqual(values, [r"S\$28,000.00"])
        self.assertIn("S$25,200.10", [row["Amount (SGD)"] for row in tables])

    def test_workspace_navigation_selects_and_highlights_the_active_page(self):
        with self.workbench() as (app, streamlit, *_):
            buttons, headings = {}, []
            streamlit.session_state = {}
            streamlit.sidebar = nullcontext()
            streamlit.html = headings.append
            streamlit.button = lambda label, **options: buttons.update({label: options})
            self.assertEqual(app.workspace_navigation(), "Overview")
            self.assertEqual(set(buttons), {"Rule Optimisation", "Overview", "Payments", "Cases", "Evaluation"})
            self.assertEqual(buttons["Overview"]["type"], "primary")
            buttons["Cases"]["on_click"](*buttons["Cases"]["args"])
            self.assertEqual(app.workspace_navigation(), "Cases")
            self.assertEqual(buttons["Cases"]["type"], "primary")
            self.assertEqual(buttons["Overview"]["type"], "secondary")
            self.assertTrue(all(button["width"] == "stretch" for button in buttons.values()))

    def test_scripted_draft_provenance_is_still_available_in_tool_trace(self):
        with self.workbench() as (app, streamlit, _, _, _, _, captions):
            streamlit.json = lambda *_args, **_kwargs: None
            app.show_trace({"client": "scripted-demo"}, [])
            self.assertIn("Draft source · Scripted investigator", captions)


if __name__ == "__main__":
    unittest.main(verbosity=2)
