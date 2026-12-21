"""Offline checks for the upload and replay controls."""

from io import StringIO
from pathlib import Path
import sys
from threading import Event
from time import monotonic, sleep
import unittest

from driftline.launch import CORE, schema_body
from driftline.ingest.replay import ReplayService

from driftline.ingest.payments import payment_groups, read_payment_csv


class WorkbenchTests(unittest.TestCase):
    def after(self, service, *, timeout=4):
        end = monotonic() + timeout
        while monotonic() < end:
            data = service.snapshot()
            if data["status"] in {"Completed", "Stopped", "Failed"}:
                return data
            sleep(0.01)
        self.fail("Replay worker did not complete within the test timeout.")

    def make_service(self, ingest, agent):
        service = ReplayService(None, lambda rows: enumerate([[row] for row in rows]), ingest, agent)
        self.addCleanup(service.thread.shutdown)
        self.addCleanup(service.stop)
        return service

    def test_upload_preserves_currency_and_timestamp_groups(self):
        sample = Path(CORE / "fixtures" / "payments.csv").read_text(encoding="utf-8")
        records = read_payment_csv(StringIO(sample))
        self.assertEqual(len(records), 12)
        self.assertEqual(sorted(len(group) for _, group in payment_groups(records)), [1] * 10 + [2])
        with self.assertRaisesRegex(ValueError, "CSV line 2"):
            read_payment_csv(StringIO(sample.replace("3500.00,SGD", "3500.00,USD", 1)))

    def test_replay_suppresses_overlapping_runs_and_counts_duplicates(self):
        started = Event()
        released = Event()

        def ingest(_, cutoff, group):
            started.set()
            released.wait(2)
            return {"payments": cutoff == 0, "duplicates": cutoff == 1, "alerts": 0, "jobs": 0}

        service = self.make_service(ingest, lambda _: False)
        self.assertTrue(service.start([1, 2], 0, run_agent=False))
        self.assertTrue(started.wait(2))
        self.assertFalse(service.start([3], 0, run_agent=False))
        released.set()
        result = self.after(service)
        self.assertEqual((result["status"], result["payments"], result["duplicates"]), ("Completed", 1, 1))

    def test_resume_can_drain_jobs_without_replaying_payments(self):
        queue = [1, 2, 3]

        def agent(_):
            return bool(queue.pop()) if queue else False

        service = self.make_service(lambda *_: self.fail("Unexpected intake."), agent)
        self.assertTrue(service.start([], 0, run_agent=True))
        self.assertEqual(self.after(service)["status"], "Completed")
        self.assertEqual(queue, [])

    def test_failed_row_reports_prior_committed_progress(self):
        def ingest(_, cutoff, group):
            if cutoff:
                raise ValueError("Unregistered account.")
            return {"payments": 1, "duplicates": 0, "alerts": 1, "jobs": 1}

        service = self.make_service(ingest, lambda _: False)
        service.start([1, 2], 0, run_agent=False)
        result = self.after(service)
        self.assertEqual((result["status"], result["processed"], result["jobs"]), ("Failed", 1, 1))
        self.assertEqual(result["error"], "Unregistered account.")

    def test_stop_finishes_in_flight_group_and_prevents_further_ingest(self):
        started, released = Event(), Event()

        def ingest(_, cutoff, group):
            if cutoff:
                self.fail("Replay accepted a group after stop.")
            started.set()
            released.wait(2)
            return {"payments": 1, "duplicates": 0, "alerts": 0, "jobs": 0}

        service = self.make_service(ingest, lambda _: False)
        service.start([1, 2], 0, run_agent=False)
        self.assertTrue(started.wait(2))
        service.stop()
        released.set()
        result = self.after(service)
        self.assertEqual((result["status"], result["processed"]), ("Stopped", 1))

    def test_bootstrap_strips_only_outer_transaction_tokens(self):
        source = schema_body(CORE / "sql" / "driftline_schema.sql")
        self.assertIn("CREATE TABLE transactions", source)
        self.assertNotIn("COMMIT;", source)
        batch = schema_body(CORE / "sql" / "driftline_batch.sql")
        self.assertIn("\nBEGIN\n", batch)
        self.assertIn("END;\n$batch$;", batch)


if __name__ == "__main__":
    unittest.main(verbosity=2)
