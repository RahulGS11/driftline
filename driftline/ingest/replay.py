"""Thread-safe controls for payment playback and the investigation worker."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock


class ReplayService:
    def __init__(self, engine, group_payments, ingest, investigate_next):
        self.engine = engine
        self.group_payments = group_payments
        self.ingest = ingest
        self.investigate_next = investigate_next
        self.state_lock = Lock()
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="driftline-replay")
        self.stop_event = Event()
        self.data = {"status": "Ready", "total": 0, "processed": 0, "payments": 0, "duplicates": 0,
                     "alerts": 0, "jobs": 0, "error": None}

    def snapshot(self):
        with self.state_lock:
            return self.data.copy()

    def start(self, rows, interval, *, run_agent):
        with self.state_lock:
            if self.data["status"] in {"Running", "Finishing", "Stopping"}:
                return False
            self.stop_event.clear()
            self.data.update(status="Running", total=len(rows), processed=0, payments=0, duplicates=0,
                             alerts=0, jobs=0, error=None)
            self.thread.submit(self._run, tuple(rows), interval, run_agent)
            return True

    def stop(self):
        with self.state_lock:
            if self.data["status"] in {"Running", "Finishing"}:
                self.stop_event.set()
                self.data["status"] = "Stopping"

    def _watch_queue(self, feed_done):
        while not self.stop_event.is_set():
            if self.investigate_next(self.engine):
                continue
            if feed_done.is_set():
                # A final group can commit between the empty queue check and this signal.
                while not self.stop_event.is_set() and self.investigate_next(self.engine):
                    pass
                return
            self.stop_event.wait(0.3)

    def _run(self, rows, interval, run_agent):
        totals = Counter()
        feed_done = Event()
        processed = 0
        problem = None
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="driftline-worker") as executor:
            agent = executor.submit(self._watch_queue, feed_done) if run_agent else None
            try:
                for index, (cutoff, group) in enumerate(self.group_payments(rows)):
                    if (index and self.stop_event.wait(interval)) or self.stop_event.is_set():
                        break
                    if agent and agent.done():
                        agent.result()
                    totals.update(self.ingest(self.engine, cutoff, group))
                    processed += len(group)
                    with self.state_lock:
                        self.data.update(totals, processed=processed)
            except Exception as exc:
                problem = exc
                self.stop_event.set()
            finally:
                feed_done.set()
                if agent is not None:
                    with self.state_lock:
                        if not self.stop_event.is_set():
                            self.data["status"] = "Finishing"
                    try:
                        agent.result()
                    except Exception as exc:
                        problem = problem or exc
        with self.state_lock:
            self.data["status"] = "Failed" if problem else "Stopped" if self.stop_event.is_set() else "Completed"
            if problem:
                self.data["error"] = str(problem) if isinstance(problem, ValueError) else (
                    f"{type(problem).__name__} while processing the replay. Committed payments and reports are retained."
                )
