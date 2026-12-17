"""Independent queue worker. Safe to run multiple processes on the same PostgreSQL database."""
import argparse
import json
import logging
import os
import signal
import time
from .engine import Engine, WorkflowError
from .queue import JobQueue
from .vendor import local_vendor

logger = logging.getLogger("healflow.worker")


def execute(engine, job):
    action, run = job["action"], job["run_id"]
    payload = json.loads(job["payload"])
    if action == "start":
        engine.create_run(payload["scenario"], run, raw=payload.get("records"), actor=job["actor"])
        engine.resume(run)
        return
    row = engine.run_state(run)
    state = row["state"]
    if action == "approve":
        if state == "review":
            engine.approve(run)
        elif state in ("running", "interrupted"):
            # A prior approval may have persisted before the worker died.
            with engine.tx() as c:
                approved = c.execute("SELECT 1 FROM events WHERE run_id=%s AND kind='approved'", (run,)).fetchone()
            if not approved:
                raise WorkflowError("Run is not awaiting approval")
            engine.resume(run)
        else:
            with engine.tx() as c:
                approved = c.execute("SELECT 1 FROM events WHERE run_id=%s AND kind='approved'", (run,)).fetchone()
            if not approved:
                raise WorkflowError("Run is not awaiting approval")
    elif action == "reject":
        if state != "blocked" or row["error"] != "Operator rejected repair":
            engine.reject(run)
    elif action == "resume":
        if state not in ("running","interrupted","completed"):
            raise WorkflowError("Run cannot be resumed")
        engine.resume(run)
    elif action == "rollback":
        if state != "rolled_back" and not engine.rollback(run):
            raise WorkflowError("Rollback conflict")
    else:
        raise WorkflowError("Unknown command")


def work_once(queue):
    job = queue.claim()
    if not job:
        return False
    try:
        execute(queue.engine, job)
    except WorkflowError as exc:
        queue.finish(job,error=str(exc))
    except Exception:
        logger.exception("worker command failed: %s",job["id"])
        queue.finish(job,error="Unexpected worker error",retry=True)
    else:
        queue.finish(job)
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.environ.get("HEALFLOW_DATABASE_URL"))
    parser.add_argument("--once", action="store_true")
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    stop=False
    def halt(*_):
        nonlocal stop
        stop=True
    signal.signal(signal.SIGTERM,halt)
    signal.signal(signal.SIGINT,halt)
    with local_vendor() as source:
        queue=JobQueue(Engine(args.dsn,source=source))
        while not stop:
            did=work_once(queue)
            if args.once:
                break
            if not did:
                time.sleep(.25)


if __name__=="__main__":
    main()
