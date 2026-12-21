"""Offline input and fixture checks for the replay lab."""

from datetime import timedelta
from decimal import Decimal
from tempfile import TemporaryDirectory
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
import sys
import unittest
from unittest.mock import patch
from contextlib import nullcontext

from driftline.ingest.cli import CATALOG, FIXTURE
from driftline.ingest.payments import HEADERS, payment, payment_groups, read_catalog, read_payments


class ReplayTests(unittest.TestCase):
    def test_demo_grows_to_three_distinct_rule_sets(self):
        coverage, catalog = read_catalog(CATALOG)
        rows = read_payments(FIXTURE)
        self.assertEqual(len(rows), 12)
        self.assertEqual(sorted({p.sender_account_id for p in rows} - catalog.keys()), [])
        stored = []
        triggered_sets = []
        for cutoff, group in payment_groups(rows):
            stored.extend(group)
            inflow = [p for p in stored if p.receiver_account_id == 100]
            outflow = [p for p in stored if p.sender_account_id == 100]
            baseline_start = cutoff - timedelta(days=31)
            daily, one, two = [cutoff - timedelta(hours=hrs) for hrs in (24, 1, 2)]
            total_in = sum(p.amount for p in inflow if p.occurred_at > daily)
            baseline = sum(p.amount for p in inflow if baseline_start < p.occurred_at <= daily)
            recent = [p for p in inflow if p.occurred_at > two]
            first = sum(p.amount for p in recent if p.occurred_at <= one)
            second = sum(p.amount for p in outflow if p.occurred_at > one)
            signals = tuple(name for name, fires in [
                ("R1", baseline_start >= coverage and baseline > 0 and total_in >= 10000
                 and total_in * 30 >= baseline * 5),
                ("R2", sum(p.amount for p in recent) >= 10000 and len({p.sender_account_id for p in recent}) >= 8),
                ("R3", first >= 10000 and second * 5 >= first * 4),
            ] if fires)
            if signals and signals not in triggered_sets:
                triggered_sets.append(signals)
        self.assertEqual(triggered_sets, [("R1",), ("R1", "R2"), ("R1", "R2", "R3")])
        self.assertEqual((first, second), (Decimal("28000"), Decimal("25200")))
        self.assertEqual(sum(len(group) == 2 for _, group in payment_groups(rows)), 1)

    def test_bad_rows_fail_validation(self):
        row = dict(zip(HEADERS, ("X", "1", "2", "12.03", "SGD", "2026-11-06T10:00:00+08:00")))
        for field, value in (("currency", "USD"), ("amount", "NaN"), ("amount", "-12"),
                             ("amount", "12.003"), ("sender_account_id", "2"), ("occurred_at", "2026-11-06T10:00:00")):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                payment({**row, field: value})

    def test_same_id_cannot_change_amount(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            path.write_text(",".join(HEADERS) + "\nA,1,2,10,SGD,2026-11-06T09:00:00+08:00\n"
                            "A,1,2,12,SGD,2026-11-06T09:00:00+08:00\n")
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                read_payments(path)

    def test_group_replay_and_late_guard(self):
        item = read_payments(FIXTURE)[0]
        sqlalchemy = ModuleType("sqlalchemy")
        sqlalchemy.text = lambda value: value
        sqlalchemy.URL = sqlalchemy.create_engine = None
        seen = []

        def engine(existing):
            def execute(sql, params=None):
                seen.append(sql)
                if "live_feed" in sql:
                    result = {"coverage_start": item.occurred_at, "watermark": item.occurred_at}
                else:
                    result = item.__dict__ if existing else None
                return NS(mappings=lambda: NS(one_or_none=lambda: result))
            return NS(begin=lambda: nullcontext(NS(execute=execute)))

        with patch.dict(sys.modules, {"sqlalchemy": sqlalchemy}):
            from driftline.ingest.database import ingest_group
            self.assertEqual(ingest_group(engine(True), item.occurred_at, [item])["duplicates"], 1)
            with self.assertRaisesRegex(ValueError, "committed replay time"):
                ingest_group(engine(False), item.occurred_at, [item])
        self.assertTrue(all("INSERT" not in sql for sql in seen))

    def test_incomplete_draft_is_saved_and_job_is_linked(self):
        cutoff = read_payments(FIXTURE)[-1].occurred_at
        job = {"job_id": 7, "case_id": 2, "cutoff": cutoff, "question": "movement", "coverage_start": cutoff}
        draft = {"status": "incomplete", "error": "Missing an observation"}
        operations = []

        def execute(sql, params=None):
            if "FOR UPDATE OF j" in sql:
                return NS(mappings=lambda: NS(one_or_none=lambda: job))
            if "driftline_case_report" in sql:
                return NS(scalar_one=lambda: {"case_id": 2})
            if "SET investigation_id" in sql:
                operations.append(("link", params["run_id"], params["job_id"]))

        conn = NS(execute=execute)

        def start(transaction, case_id, at, mode):
            with transaction.begin() as attached:
                self.assertIs(attached, conn)
            operations.append(("start", case_id, at, mode))
            return 9

        def finish(transaction, run_id, result):
            with transaction.begin() as attached:
                self.assertIs(attached, conn)
            operations.append(("finish", run_id, result["status"]))

        modules = {
            "sqlalchemy": NS(text=lambda query: query),
            "driftline.investigation.runner": NS(investigate=lambda *_: draft, DISCOVERY_PROMPT="day8-v1"),
            "driftline.investigation.tools": NS(CaseTools=type("Tools", (), {"__init__": lambda self, *a, **k: None}),
                                               TOOLS=[], TOOL_SCHEMA=[]),
            "driftline.investigation.runs": NS(start_run=start, finish_run=finish),
        }
        with patch.dict(sys.modules, modules):
            from driftline.investigation.worker import process_next
            self.assertTrue(process_next(NS(begin=lambda: nullcontext(conn))))
        self.assertEqual(operations, [
            ("start", 2, cutoff, "adaptive_agent"), ("finish", 9, "incomplete"), ("link", 9, 7),
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)
