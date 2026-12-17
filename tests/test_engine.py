import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from healflow.engine import Engine, WorkflowError, normalize, CANONICAL, MAPPINGS, source_fixture, TransientError


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "engine.db"
        self.engine = Engine(self.path, sleeper=lambda _: None)
        self.before = self.engine.snapshot()["inventory"]

    def get(self, run):
        return next(r for r in self.engine.snapshot()["runs"] if r["id"] == run)

    def test_healthy(self):
        r = self.engine.start("healthy")
        self.assertEqual(self.get(r)["state"], "completed")
        self.assertEqual(self.engine.snapshot()["revision"], 1)

    def test_drift_waits_before_write(self):
        r = self.engine.start("schema_drift")
        self.assertEqual(self.get(r)["state"], "review")
        self.assertEqual(self.engine.snapshot()["inventory"], self.before)
        self.assertEqual(self.engine.snapshot()["revision"], 0)

    def test_approved_drift(self):
        r = self.engine.start("schema_drift")
        self.engine.approve(r)
        self.assertEqual(self.get(r)["state"], "completed")
        self.assertEqual(self.get(r)["version"], "v2")
        self.assertEqual(self.engine.snapshot()["inventory"], normalize(source_fixture("schema_drift", 1), MAPPINGS["v2"]))

    def test_reject(self):
        r = self.engine.start("schema_drift")
        self.engine.reject(r)
        self.assertEqual(self.get(r)["state"], "blocked")
        self.assertEqual(self.before, self.engine.snapshot()["inventory"])

    def test_ambiguous_never_writes(self):
        r = self.engine.start("ambiguous")
        self.assertIn("Ambiguous", self.get(r)["error"])
        self.assertEqual(self.engine.snapshot()["revision"], 0)

    def test_invalid_never_writes(self):
        r = self.engine.start("invalid")
        self.assertEqual(self.get(r)["state"], "blocked")
        self.assertEqual(self.engine.snapshot()["inventory"], self.before)

    def test_transient_retries(self):
        r = self.engine.start("transient")
        self.assertEqual(self.get(r)["state"], "completed")
        self.assertEqual([x["kind"] for x in self.get(r)["events"]].count("retry"), 2)

    def test_retries_bounded(self):
        with patch("healflow.engine.source_fixture", side_effect=TransientError("down")) as src:
            r = self.engine.start("transient")
            self.assertEqual(src.call_count, 3)
        self.assertEqual(self.get(r)["state"], "blocked")

    def test_resume_after_reopen(self):
        r = self.engine.start("crash_after_write")
        self.assertEqual(self.get(r)["state"], "interrupted")
        self.assertEqual(self.engine.snapshot()["revision"], 1)
        self.engine = Engine(self.path)
        self.engine.resume(r)
        self.assertEqual(self.get(r)["state"], "completed")
        self.assertEqual(self.engine.snapshot()["revision"], 1)
        self.assertIn("deduplicated", [e["kind"] for e in self.get(r)["events"]])

    def test_resume_review_no_bypass(self):
        r = self.engine.start("schema_drift")
        self.engine.resume(r)
        self.assertEqual(self.get(r)["state"], "review")

    def test_duplicate_approval_rejected(self):
        r = self.engine.start("schema_drift")
        self.engine.approve(r)
        with self.assertRaises(WorkflowError):
            self.engine.approve(r)
        self.assertEqual(self.engine.snapshot()["revision"], 1)

    def test_rollback_restores(self):
        r = self.engine.start("healthy")
        self.assertTrue(self.engine.rollback(r))
        self.assertEqual(self.engine.snapshot()["inventory"], self.before)
        self.assertEqual(self.get(r)["state"], "rolled_back")

    def test_rollback_conflict_no_overwrite(self):
        r = self.engine.start("healthy")
        self.engine.start("healthy")
        self.assertFalse(self.engine.rollback(r))
        self.assertEqual(self.engine.snapshot()["revision"], 2)

    def test_stale_review_blocked(self):
        r = self.engine.start("schema_drift")
        self.engine.start("healthy")
        self.engine.approve(r)
        self.assertEqual(self.get(r)["state"], "blocked")
        self.assertIn("Stale", self.get(r)["error"])

    def test_unknown_run(self):
        with self.assertRaises(WorkflowError):
            self.engine.resume("missing")

    def test_unknown_scenario(self):
        with self.assertRaises(WorkflowError):
            self.engine.start("arbitrary")

    def test_normalize_rejects_bool(self):
        with self.assertRaises(WorkflowError):
            normalize([{"sku": "x", "price_cents": 10, "stock": True}], CANONICAL)

    def test_normalize_rejects_duplicates(self):
        row = {"sku": "x", "price_cents": 10, "stock": 1}
        with self.assertRaises(WorkflowError):
            normalize([row, row], CANONICAL)

    def test_normalize_rejects_unbounded(self):
        with self.assertRaises(WorkflowError):
            normalize([{"sku": "x", "price_cents": 10**9, "stock": 1}], CANONICAL)

    def test_run_audit_persists(self):
        r = self.engine.start("healthy")
        self.engine = Engine(self.path)
        self.assertEqual(self.get(r)["events"][-1]["kind"], "verified")

    def test_no_inventory_changes_on_unknown_identity(self):
        raw = [{"sku":"other","price_cents":10,"stock":2}]
        with patch("healflow.engine.source_fixture", return_value=raw):
            r = self.engine.start("healthy")
        self.assertEqual(self.get(r)["state"], "blocked")
        self.assertEqual(self.engine.snapshot()["inventory"], self.before)

    def test_rollback_only_once(self):
        r = self.engine.start("healthy")
        self.engine.rollback(r)
        with self.assertRaises(WorkflowError):
            self.engine.rollback(r)
