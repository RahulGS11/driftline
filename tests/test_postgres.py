"""Integration checks. CI provisions an empty PostgreSQL service for this suite."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from os import getenv
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4


@skipUnless(getenv("DRIFTLINE_TEST_POSTGRES"), "requires the isolated PostgreSQL CI service")
class PostgresTests(TestCase):
    def setUp(self):
        from driftline.ingest.cli import CATALOG
        from driftline.ingest.database import connect
        from driftline.launch import install

        password = getenv("DRIFTLINE_DB_PASSWORD", "synthetic-demo")
        database = "driftline_live_test_" + uuid4().hex
        install(database, "postgres", password, CATALOG)
        self.engine = connect(password, database=database)
        self.addCleanup(self.drop_database, database, password)
        self.addCleanup(self.engine.dispose)

    @staticmethod
    def drop_database(database, password):
        import psycopg
        from psycopg import sql
        with psycopg.connect(dbname="postgres", user="postgres", password=password, autocommit=True,
                             host=getenv("DRIFTLINE_DB_HOST", "127.0.0.1"),
                             port=int(getenv("DRIFTLINE_DB_PORT", "5432"))) as connection:
            connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))

    def rows(self):
        from driftline.ingest.cli import FIXTURE
        from driftline.ingest.payments import payment_groups, read_payments

        return list(payment_groups(read_payments(FIXTURE)))

    def test_replay_and_failed_group_leave_database_consistent(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError
        from driftline.ingest.database import ingest_group

        groups = self.rows()
        at, first = groups[0]
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            ingest_group(self.engine, at, [*first, replace(first[0], payment_id="unknown", receiver_account_id=999999)])
        with self.assertRaises(IntegrityError):
            ingest_group(self.engine, at, [first[0], first[0]])
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT count(*) FROM public.live_receipts")).scalar_one(), 0)
            self.assertIsNone(connection.execute(text("SELECT watermark FROM public.live_feed")).scalar_one())
        for at, rows in groups:
            ingest_group(self.engine, at, rows)
        for at, rows in groups:
            self.assertEqual(ingest_group(self.engine, at, rows)["duplicates"], len(rows))
        at, first = groups[0]
        with self.assertRaisesRegex(ValueError, "already exists"):
            ingest_group(self.engine, at, [replace(first[0], amount=first[0].amount + 1)])
        with self.assertRaisesRegex(ValueError, "committed replay time"):
            ingest_group(self.engine, at, [replace(first[0], payment_id="new-but-late")])

    def test_worker_skips_locked_job_and_analyst_owns_review(self):
        from sqlalchemy import text
        from driftline.database import ASSESSMENTS, save_review
        from driftline.ingest.cli import verify_demo
        from driftline.ingest.database import ingest_group
        from driftline.investigation.worker import process_next

        for at, rows in self.rows():
            ingest_group(self.engine, at, rows)
        with patch.dict("os.environ", {"DRIFTLINE_NO_LLM": "1"}):
            with self.engine.begin() as holder:
                first = holder.execute(text("SELECT job_id FROM public.live_jobs ORDER BY job_id LIMIT 1 FOR UPDATE")).scalar_one()
                with ThreadPoolExecutor() as executor:
                    self.assertTrue(executor.submit(process_next, self.engine).result(timeout=10))
                self.assertIsNone(holder.execute(text("SELECT investigation_id FROM public.live_jobs WHERE job_id=:job"),
                                                 {"job": first}).scalar_one())
            while process_next(self.engine):
                pass
        verify_demo(self.engine)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT status FROM public.cases")).scalar_one(), "new")
            self.assertEqual(connection.execute(text("SELECT count(*) FROM public.investigations "
                                                     "WHERE status='completed' AND model_id='scripted-demo'")).scalar_one(), 3)
            case = connection.execute(text("SELECT case_id FROM public.cases")).scalar_one()
        save_review(self.engine, case, next(iter(ASSESSMENTS)), "in_review", "Synthetic review", None)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text("SELECT status FROM public.cases")).scalar_one(), "in_review")

    def test_v2_alerts_keep_links_and_suppress_unchanged_value(self):
        from sqlalchemy import text
        from driftline.ingest.database import ingest_group
        from driftline.rules.persist import record_v2

        groups = self.rows()
        for at, rows in groups:
            ingest_group(self.engine, at, rows, version="v2")
        with self.engine.begin() as connection:
            self.assertGreater(connection.execute(text("SELECT count(*) FROM public.alerts WHERE rule_version='v2'")).scalar_one(), 0)
            self.assertGreater(connection.execute(text("SELECT count(*) FROM public.alert_transactions")).scalar_one(), 0)
            row = connection.execute(text("SELECT customer_id, evaluated_at FROM public.alerts "
                                          "ORDER BY evaluated_at DESC LIMIT 1")).mappings().one()
            coverage = connection.execute(text("SELECT coverage_start FROM public.live_feed")).scalar_one()
            self.assertEqual(record_v2(connection, row["evaluated_at"], coverage, row["customer_id"]), 0)

    def test_payout_tools_use_the_case_cutoff_and_rank_by_value(self):
        from datetime import timedelta

        from sqlalchemy import text

        from driftline.ingest.database import ingest_group
        from driftline.investigation.payout_tools import PayoutTools

        for at, rows in self.rows():
            ingest_group(self.engine, at, rows)
        with self.engine.begin() as connection:
            cutoff = connection.execute(text("SELECT max(cutoff) FROM public.live_jobs")).scalar_one()
            coverage = connection.execute(text("SELECT coverage_start FROM public.live_feed")).scalar_one()
            case = connection.execute(text("SELECT case_id FROM public.cases")).scalar_one()
            snapshot = connection.execute(text(
                "SELECT public.driftline_case_report(:case, :cutoff, :coverage)"
            ), {"case": case, "cutoff": cutoff, "coverage": coverage}).scalar_one()
            # A later transaction stays outside the case cutoff and the outgoing denominator.
            connection.execute(text("""
                INSERT INTO public.transactions (sender_account_id, receiver_account_id, amount, occurred_at)
                VALUES (100, 301, 50000, :after_cutoff)
            """), {"after_cutoff": cutoff + timedelta(minutes=1)})
        tools = PayoutTools(self.engine, snapshot, cutoff, case_id=case, coverage=coverage)
        tx = tools.run("get_transaction_history", {"direction": "outgoing"})
        self.assertEqual(tx["details"]["linked_outgoing_recipient_ids"], [301])
        share = tools.run("get_recipient_payout_share", {"account_id": 301})["facts"]
        self.assertEqual(share["recipient_outgoing_sgd"], 25200)
        self.assertEqual(share["total_outgoing_sgd"], 25200)
        self.assertEqual(tools.run("get_recipient_payment_cadence", {"account_id": 301})["facts"]["prior_intervals_days"], [])
