from tests.support import isolated_database
import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from healflow.api import create_app
from healflow.engine import Engine, source_fixture
from healflow.queue import JobQueue, QueueConflict
from healflow.worker import work_once, execute


KEYS={role:(role+"-")*16 for role in ("admin","operator","viewer")}


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.path=self.enterContext(isolated_database())
        self.engine=Engine(self.path,sleeper=lambda _:None)
        self.now=100
        self.queue=JobQueue(self.engine, now=lambda:self.now,lease_seconds=10)

    def start(self,key="test-key-1",scenario="healthy"):
        return self.queue.enqueue("operator",key,"start",{"scenario":scenario})[0]

    def test_idempotent_enqueue(self):
        a=self.start()
        self.assertEqual(a["id"],self.start()["id"])
        with self.assertRaises(QueueConflict):
            self.start(scenario="schema_drift")

    def test_concurrent_claim_once(self):
        self.start()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(lambda _:self.queue.claim(), range(8)))
        self.assertEqual(sum(r is not None for r in result),1)

    def test_concurrent_idempotency(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(lambda _:self.start(),range(8)))
        self.assertEqual(len({r["id"] for r in result}),1)

    def test_expired_lease_recovered(self):
        jid=self.start()["id"]
        a=self.queue.claim()
        self.now+=11
        b=self.queue.claim()
        self.assertEqual(a["id"],b["id"])
        self.assertNotEqual(a["lease_token"],b["lease_token"])
        self.assertFalse(self.queue.finish(a))
        self.assertTrue(self.queue.finish(b))
        self.assertEqual(self.queue.get(jid)["state"],"completed")

    def test_worker_crash_after_effect(self):
        j=self.start()
        claimed=self.queue.claim()
        execute(self.engine,claimed) # process disappears before acknowledging queue
        self.assertEqual(self.engine.snapshot()["revision"],1)
        self.now+=11
        self.queue=JobQueue(Engine(self.path),now=lambda:self.now,lease_seconds=10)
        self.assertTrue(work_once(self.queue))
        self.assertEqual(self.engine.snapshot()["revision"],1)
        self.assertEqual(self.queue.get(j["id"])["state"],"completed")

    def test_max_expired_claims(self):
        j=self.start()
        for _ in range(3):
            self.assertIsNotNone(self.queue.claim())
            self.now+=11
        self.assertIsNone(self.queue.claim())
        self.assertEqual(self.queue.get(j["id"])["state"],"dead")

    def test_pending_action_conflict(self):
        j=self.start(scenario="schema_drift")
        work_once(self.queue)
        self.queue.enqueue("admin","approve-key","approve",{},j["run_id"])
        with self.assertRaises(QueueConflict):
            self.queue.enqueue("admin","reject-key","reject",{},j["run_id"])

    def test_persistent_rate_limit(self):
        self.assertTrue(self.queue.allow("viewer",limit=1))
        self.assertFalse(self.queue.allow("viewer",limit=1))
        self.now+=60
        self.assertTrue(self.queue.allow("viewer",limit=1))

    def test_external_feed(self):
        j=self.queue.enqueue("operator","external1","start",{"scenario":"ingested","records":source_fixture("schema_drift",1)})[0]
        work_once(self.queue)
        self.assertEqual(self.engine.run_state(j["run_id"])["state"],"review")

    def test_action_replay_after_approval(self):
        j=self.start(scenario="schema_drift")
        work_once(self.queue)
        self.queue.enqueue("admin","approval1","approve",{},j["run_id"])
        job=self.queue.claim()
        execute(self.engine,job)
        revision=self.engine.snapshot()["revision"]
        self.now+=11
        work_once(self.queue)
        self.assertEqual(self.engine.snapshot()["revision"],revision)

    def test_failed_rollback_job(self):
        a=self.start()
        work_once(self.queue)
        self.start("test-key-2")
        work_once(self.queue)
        j=self.queue.enqueue("admin","rollback-1","rollback",{},a["run_id"])[0]
        work_once(self.queue)
        self.assertEqual(self.queue.get(j["id"])["state"],"dead")

    def test_retry_budget_persists_across_restart(self):
        def interrupt(*_):
            raise KeyboardInterrupt
        self.engine.source=interrupt
        r=self.engine.create_run("healthy")
        for _ in range(3):
            with self.assertRaises(KeyboardInterrupt):
                self.engine.resume(r)
        self.engine=Engine(self.path)
        self.engine.resume(r)
        self.assertEqual(self.engine.run_state(r)["state"],"blocked")


class APITests(unittest.TestCase):
    def setUp(self):
        self.path=self.enterContext(isolated_database())
        self.client=TestClient(create_app(self.path,KEYS,["testserver"],demo_enabled=True))
        self.addCleanup(self.client.close)
        self.queue=JobQueue(Engine(self.path))

    @staticmethod
    def headers(role="operator",key="request-123"):
        return {"Authorization":"Bearer "+KEYS[role],"Idempotency-Key":key}

    def test_missing_and_invalid_token(self):
        self.assertEqual(self.client.get("/v1/state").status_code,401)
        self.assertEqual(self.client.get("/v1/state",headers={"Authorization":"Bearer wrong"}).status_code,401)

    def test_viewer_cannot_submit(self):
        r=self.client.post("/v1/scenarios",json={"scenario":"healthy"},headers=self.headers("viewer"))
        self.assertEqual(r.status_code,403)

    def test_operator_cannot_approve(self):
        r=self.client.post("/v1/runs/doesnotexist/commands",json={"action":"approve"},headers=self.headers())
        self.assertEqual(r.status_code,403)

    def test_idempotency_required(self):
        r=self.client.post("/v1/scenarios",json={"scenario":"healthy"},headers={"Authorization":"Bearer "+KEYS["operator"]})
        self.assertEqual(r.status_code,400)

    def test_http_end_to_end_feed(self):
        headers=self.headers()
        raw={"records":source_fixture("schema_drift",1)}
        a=self.client.post("/v1/feeds",json=raw,headers=headers)
        self.assertEqual(a.status_code,202)
        b=self.client.post("/v1/feeds",json=raw,headers=headers)
        self.assertEqual(b.status_code,200)
        self.assertEqual(a.json()["id"],b.json()["id"])
        work_once(self.queue)
        run=a.json()["run_id"]
        snapshot=self.client.get("/v1/state",headers=self.headers("viewer")).json()
        self.assertEqual(snapshot["runs"][0]["state"],"review")
        c=self.client.post(f"/v1/runs/{run}/commands",json={"action":"approve"},headers=self.headers("admin","approve-123"))
        self.assertEqual(c.status_code,202)
        work_once(self.queue)
        self.assertEqual(self.queue.engine.run_state(run)["state"],"completed")

    def test_body_limit(self):
        r=self.client.post("/v1/feeds",content=b"x"*140001,headers=self.headers())
        self.assertEqual(r.status_code,413)

    def test_schema_rejects_extra(self):
        r=self.client.post("/v1/scenarios",json={"scenario":"healthy","unexpected":7},headers=self.headers())
        self.assertEqual(r.status_code,422)

    def test_metrics_and_health(self):
        self.assertEqual(self.client.get("/readyz").status_code,200)
        self.assertEqual(self.client.get("/metrics").status_code,401)
        self.assertIn("healflow_jobs",self.client.get("/metrics",headers=self.headers("viewer")).text)

    def test_demo_disabled(self):
        app=create_app(self.path,KEYS,["testserver"],demo_enabled=False)
        with TestClient(app) as c:
            self.assertEqual(c.post("/v1/scenarios",json={"scenario":"healthy"},headers=self.headers()).status_code,403)

    def test_invalid_key_config(self):
        with self.assertRaises(RuntimeError):
            create_app(self.path,{"admin":"short"})


class AdminTests(unittest.TestCase):
    def test_catalog_initialization_and_backup(self):
        from healflow.admin import initialize_catalog, backup
        from healflow.engine import WorkflowError
        with tempfile.TemporaryDirectory() as tmp, isolated_database() as db:
            dest=Path(tmp)/"backup.dump"
            catalog=[{"sku":"CUSTOM","price_cents":425,"stock":12}]
            initialize_catalog(db,catalog)
            self.assertEqual(Engine(db).snapshot()["inventory"],catalog)
            backup(db,dest)
            import subprocess
            archive = subprocess.check_output(["pg_restore", "--file=-", str(dest)], text=True)
            self.assertIn("CUSTOM", archive)
            with self.assertRaises(FileExistsError):
                backup(db,dest)
            q=JobQueue(Engine(db))
            q.enqueue("operator","catalog-test","start",{"scenario":"healthy"})
            with self.assertRaises(RuntimeError):
                initialize_catalog(db,catalog)
