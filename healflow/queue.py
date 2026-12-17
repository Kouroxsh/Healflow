"""Transactional PostgreSQL command queue with leased, non-blocking claims."""
from __future__ import annotations

import time
import uuid
from .engine import Engine, encode


class QueueConflict(Exception):
    pass


class JobQueue:
    def __init__(self, engine: Engine, *, now=time.time, lease_seconds=60):
        self.engine = engine
        self.now = now
        self.lease_seconds = lease_seconds

    def allow(self, actor, limit=120):
        window = int(self.now()) // 60
        if limit < 1:
            return False
        with self.engine.tx() as c:
            row = c.execute("""INSERT INTO api_limits(actor,window_start,count) VALUES(%s,%s,1)
                ON CONFLICT(actor) DO UPDATE SET
                    count=CASE WHEN api_limits.window_start=excluded.window_start THEN api_limits.count+1 ELSE 1 END,
                    window_start=excluded.window_start
                WHERE api_limits.window_start<>excluded.window_start OR api_limits.count<%s
                RETURNING count""", (actor,window,limit)).fetchone()
            return row is not None

    def enqueue(self, actor, idem, action, payload, run_id=None):
        data = encode(payload)
        now = self.now()
        with self.engine.tx() as c:
            # Serialize admission (not claiming) to preserve queue capacity and
            # idempotency even if several API processes submit simultaneously.
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || ':healflow:enqueue', 0))")
            old = c.execute("SELECT * FROM jobs WHERE actor=%s AND idem=%s", (actor,idem)).fetchone()
            if old:
                if old["action"] != action or old["payload"] != data or (run_id and old["run_id"] != run_id):
                    raise QueueConflict("Idempotency key already used for a different request")
                return self._public(old), False
            if action != "start":
                if not c.execute("SELECT 1 FROM runs WHERE id=%s", (run_id,)).fetchone():
                    raise QueueConflict("Unknown run")
                if c.execute("SELECT 1 FROM jobs WHERE run_id=%s AND state IN ('queued','running')", (run_id,)).fetchone():
                    raise QueueConflict("A command is already pending for this run")
            pending = c.execute("SELECT COUNT(*) AS n FROM jobs WHERE state IN ('queued','running')").fetchone()["n"]
            if pending >= 1000:
                raise QueueConflict("Queue capacity reached")
            jid = uuid.uuid4().hex
            run_id = run_id or jid
            row = c.execute("""INSERT INTO jobs(id,actor,idem,action,run_id,payload,state,available,created,updated)
                         VALUES(%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s) RETURNING *""",
                      (jid,actor,idem,action,run_id,data,now,now,now)).fetchone()
            return self._public(row), True

    @staticmethod
    def _public(row):
        return {k: row[k] for k in ("id","actor","action","run_id","state","attempts","created","updated","error")}

    def get(self, jid):
        with self.engine.tx(read_only=True) as c:
            row = c.execute("SELECT * FROM jobs WHERE id=%s", (jid,)).fetchone()
            return self._public(row) if row else None

    def recent(self):
        with self.engine.tx(read_only=True) as c:
            return [self._public(r) for r in c.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 50")]

    def claim(self):
        now = self.now()
        with self.engine.tx() as c:
            c.execute("""WITH exhausted AS (
                SELECT id FROM jobs WHERE state='running' AND lease_until<=%s AND attempts>=3
                FOR UPDATE SKIP LOCKED)
                UPDATE jobs SET state='dead',error='Worker attempts exhausted',updated=%s,
                lease_token=NULL,lease_until=NULL FROM exhausted WHERE jobs.id=exhausted.id""",(now,now))
            row = c.execute("""SELECT * FROM jobs WHERE
                (state='queued' AND available<=%s) OR (state='running' AND lease_until<=%s AND attempts<3)
                ORDER BY created,id LIMIT 1 FOR UPDATE SKIP LOCKED""",(now,now)).fetchone()
            if not row:
                return None
            lease = uuid.uuid4().hex
            return c.execute("""UPDATE jobs SET state='running', attempts=attempts+1,lease_token=%s,
                         lease_until=%s,updated=%s WHERE id=%s RETURNING *""",
                         (lease,now+self.lease_seconds,now,row["id"])).fetchone()

    def finish(self, job, *, error=None, retry=False):
        now = self.now()
        state = "completed" if error is None else ("queued" if retry and job["attempts"] < 3 else "dead")
        with self.engine.tx() as c:
            row = c.execute("""UPDATE jobs SET state=%s,error=%s,lease_token=NULL,lease_until=NULL,
                       available=%s,updated=%s WHERE id=%s AND state='running' AND lease_token=%s""",
                      (state,error,now+2**job["attempts"] if state=="queued" else now,now,job["id"],job["lease_token"]))
            return row.rowcount == 1

    def metrics(self):
        with self.engine.tx(read_only=True) as c:
            by = {r["state"]:r["n"] for r in c.execute("SELECT state, COUNT(*) n FROM jobs GROUP BY state")}
        return {s:by.get(s,0) for s in ("queued","running","completed","dead")}
