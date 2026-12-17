"""Integration tests for PostgreSQL-specific concurrency guarantees."""
from concurrent.futures import ThreadPoolExecutor
import unittest

from healflow.engine import Engine, WorkflowError
from healflow.queue import JobQueue
from healflow.db import migrate
from tests.support import isolated_database


class PostgreSQLTests(unittest.TestCase):
    def setUp(self):
        self.dsn = self.enterContext(isolated_database())
        self.engine = Engine(self.dsn, sleeper=lambda _: None)
        self.queue = JobQueue(self.engine)

    def test_locked_job_is_skipped(self):
        first, _ = self.queue.enqueue("operator", "first", "start", {"scenario": "healthy"})
        second, _ = self.queue.enqueue("operator", "second", "start", {"scenario": "healthy"})
        with self.engine.tx() as c:
            c.execute("SELECT id FROM jobs WHERE id=%s FOR UPDATE", (first["id"],))
            self.assertEqual(self.queue.claim()["id"], second["id"])
        self.assertEqual(self.queue.claim()["id"], first["id"])

    def test_atomic_rate_limit(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            result = list(pool.map(lambda _: self.queue.allow("viewer", limit=1), range(8)))
        self.assertEqual(sum(result), 1)

    def test_concurrent_migration_preserves_data(self):
        run = self.engine.start("healthy")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: migrate(self.dsn), range(4)))
        self.assertEqual(Engine(self.dsn).run_state(run)["state"], "completed")
        with self.engine.tx(read_only=True) as c:
            self.assertEqual(c.execute("SELECT count(*) AS n FROM schema_migrations").fetchone()["n"], 1)

    def test_concurrent_approval_cannot_commit_stale_inventory(self):
        runs = [self.engine.start("schema_drift") for _ in range(2)]
        def approve(run):
            try:
                self.engine.approve(run)
            except WorkflowError:
                pass
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(approve, runs))
        states = [self.engine.run_state(run)["state"] for run in runs]
        self.assertEqual(states.count("completed"), 1)
        self.assertEqual(self.engine.snapshot()["revision"], 1)
