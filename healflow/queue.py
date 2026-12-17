"""Transactional, recoverable job queue on a shared local SQLite database."""
from __future__ import annotations

import json
import time
import uuid
from .engine import Engine, WorkflowError, encode


class QueueConflict(Exception):
    pass


class JobQueue:
    def __init__(self, engine: Engine, *, now=time.time, lease_seconds=60):
        self.engine = engine
        self.now = now
        self.lease_seconds = lease_seconds
        with engine.tx() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY, actor TEXT NOT NULL, idem TEXT NOT NULL,
                action TEXT NOT NULL, run_id TEXT NOT NULL, payload TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                lease_token TEXT, lease_until REAL, available REAL NOT NULL,
                created REAL NOT NULL, updated REAL NOT NULL, error TEXT,
                UNIQUE(actor,idem))""")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS active_job_per_run ON jobs(run_id) WHERE state IN ('queued','running')")
            c.execute("CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(state,available,lease_until)")
            c.execute("CREATE TABLE IF NOT EXISTS api_limits(actor TEXT PRIMARY KEY, window INTEGER NOT NULL, count INTEGER NOT NULL)")

    def allow(self, actor, limit=120):
        window = int(self.now()) // 60
        with self.engine.tx() as c:
            row = c.execute("SELECT window,count FROM api_limits WHERE actor=?", (actor,)).fetchone()
            if row is None or row["window"] != window:
                c.execute("INSERT INTO api_limits VALUES(?,?,1) ON CONFLICT(actor) DO UPDATE SET window=excluded.window,count=1", (actor,window))
                return True
            if row["count"] >= limit:
                return False
            c.execute("UPDATE api_limits SET count=count+1 WHERE actor=?", (actor,))
            return True

    def enqueue(self, actor, idem, action, payload, run_id=None):
        data = encode(payload)
        now = self.now()
        with self.engine.tx() as c:
            old = c.execute("SELECT * FROM jobs WHERE actor=? AND idem=?", (actor,idem)).fetchone()
            if old:
                if old["action"] != action or old["payload"] != data or (run_id and old["run_id"] != run_id):
                    raise QueueConflict("Idempotency key already used for a different request")
                return self._public(old), False
            if action != "start":
                if not c.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone():
                    raise QueueConflict("Unknown run")
                if c.execute("SELECT 1 FROM jobs WHERE run_id=? AND state IN ('queued','running')", (run_id,)).fetchone():
                    raise QueueConflict("A command is already pending for this run")
            pending = c.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0]
            if pending >= 1000:
                raise QueueConflict("Queue capacity reached")
            jid = uuid.uuid4().hex
            run_id = run_id or jid
            c.execute("""INSERT INTO jobs(id,actor,idem,action,run_id,payload,state,available,created,updated)
                         VALUES(?,?,?,?,?,?,'queued',?,?,?)""",
                      (jid,actor,idem,action,run_id,data,now,now,now))
            return self._public(c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()), True

    @staticmethod
    def _public(row):
        return {k: row[k] for k in ("id","actor","action","run_id","state","attempts","created","updated","error")}

    def get(self, jid):
        with self.engine.tx() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            return self._public(row) if row else None

    def recent(self):
        with self.engine.tx() as c:
            return [self._public(r) for r in c.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 50")]

    def claim(self):
        now = self.now()
        with self.engine.tx() as c:
            c.execute("""UPDATE jobs SET state='dead',error='Worker attempts exhausted',updated=?
                         WHERE state='running' AND lease_until<=? AND attempts>=3""",(now,now))
            row = c.execute("""SELECT * FROM jobs WHERE
                (state='queued' AND available<=?) OR (state='running' AND lease_until<=? AND attempts<3)
                ORDER BY created LIMIT 1""",(now,now)).fetchone()
            if not row:
                return None
            lease = uuid.uuid4().hex
            c.execute("""UPDATE jobs SET state='running', attempts=attempts+1,lease_token=?,
                         lease_until=?,updated=? WHERE id=?""",(lease,now+self.lease_seconds,now,row["id"]))
            return dict(c.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def finish(self, job, *, error=None, retry=False):
        now = self.now()
        state = "completed" if error is None else ("queued" if retry and job["attempts"] < 3 else "dead")
        with self.engine.tx() as c:
            row = c.execute("""UPDATE jobs SET state=?,error=?,lease_token=NULL,lease_until=NULL,
                       available=?,updated=? WHERE id=? AND state='running' AND lease_token=?""",
                      (state,error,now+2**job["attempts"] if state=="queued" else now,now,job["id"],job["lease_token"]))
            return row.rowcount == 1

    def metrics(self):
        with self.engine.tx() as c:
            by = {r["state"]:r["n"] for r in c.execute("SELECT state, COUNT(*) n FROM jobs GROUP BY state")}
        return {s:by.get(s,0) for s in ("queued","running","completed","dead")}
