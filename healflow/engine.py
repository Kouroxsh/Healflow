"""Durable, bounded repair of a sample inventory synchronization workflow."""
from __future__ import annotations

import json
import time
import uuid
import re
from typing import Any

from .db import database_url, migrate, transaction

FIELDS = ("sku", "price_cents", "stock")
CANONICAL = {"sku": "sku", "price_cents": "price_cents", "stock": "stock"}
# Explicitly known, reviewed schema variants. Never run generated code.
MAPPINGS = {
    "v1": CANONICAL,
    "v2": {"sku": "product.code", "price_cents": "pricing.amount_cents", "stock": "inventory.available"},
}
SCENARIOS = ("healthy", "schema_drift", "transient", "ambiguous", "invalid", "crash_after_write")


class WorkflowError(Exception):
    pass


class TransientError(WorkflowError):
    pass


class SimulatedCrash(WorkflowError):
    pass


def encode(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def extract(raw: dict, mapping: dict) -> dict:
    item = {}
    try:
        for field in FIELDS:
            value = raw
            for key in mapping[field].split("."):
                value = value[key]
            item[field] = value
    except (KeyError, TypeError) as exc:
        raise WorkflowError("Source record does not match the approved schema") from exc
    if not isinstance(item["sku"], str) or not item["sku"] or len(item["sku"]) > 64:
        raise WorkflowError("Invalid SKU")
    for field in ("price_cents", "stock"):
        if type(item[field]) is not int or not 0 <= item[field] <= 10_000_000:
            raise WorkflowError(f"Invalid {field}; expected bounded non-negative integer")
    return item


def normalize(records: list, mapping: dict) -> list:
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise WorkflowError("Expected 1–100 inventory records")
    items = [extract(r, mapping) for r in records]
    if len({r["sku"] for r in items}) != len(items):
        raise WorkflowError("Duplicate SKU; refusing changes")
    return sorted(items, key=lambda x: x["sku"])


def candidates(records: list, expected_skus: set[str]) -> list[tuple[str, list]]:
    """Only choose reviewed mappings, require valid rows and unchanged product identity."""
    found = []
    for version, mapping in MAPPINGS.items():
        try:
            rows = normalize(records, mapping)
            if {r["sku"] for r in rows} == expected_skus:
                found.append((version, rows))
        except WorkflowError:
            continue
    return found


def source_fixture(scenario: str, attempt: int) -> list:
    """Isolated vendor simulator. No external traffic or customer data."""
    original = [{"sku": "KB-01", "price_cents": 7900, "stock": 14},
                {"sku": "MS-02", "price_cents": 3500, "stock": 8},
                {"sku": "HD-03", "price_cents": 8900, "stock": 5}]
    if scenario == "transient" and attempt < 3:
        raise TransientError("Vendor returned simulated HTTP 503")
    if scenario in ("schema_drift", "ambiguous", "invalid"):
        nested = [{"product": {"code": r["sku"]},
                   "pricing": {"amount_cents": r["price_cents"] + 200},
                   "inventory": {"available": r["stock"] + 2}} for r in original]
        if scenario == "ambiguous":
            for flat, row in zip(original, nested):
                row.update(flat)
        if scenario == "invalid":
            nested[0]["pricing"]["amount_cents"] = -7900
        return nested
    return original


class Engine:
    def __init__(self, dsn=None, *, sleeper=time.sleep, source=None):
        self.dsn = database_url(dsn)
        self.sleeper = sleeper
        self.source = source
        migrate(self.dsn)

    def tx(self, *, read_only=False):
        return transaction(self.dsn, read_only=read_only)

    def _revision(self, c, *, lock=False):
        query = "SELECT value FROM meta WHERE key='revision'"
        return c.execute(query + (" FOR UPDATE" if lock else "")).fetchone()["value"]

    def _event(self, c, run, kind, detail):
        c.execute("INSERT INTO events(run_id,kind,detail,at) VALUES (%s,%s,%s,%s)",
                  (run, kind, detail, time.time()))

    def _update(self, c, run, **values):
        # Column names only come from internal calls.
        values["updated"] = time.time()
        c.execute("UPDATE runs SET " + ",".join(k + "=%s" for k in values) + " WHERE id=%s",
                  [*values.values(), run])

    def _inventory(self, c):
        return [dict(r) for r in c.execute("SELECT * FROM inventory ORDER BY sku")]

    def _run(self, c, run, *, lock=True):
        row = c.execute("SELECT * FROM runs WHERE id=%s" + (" FOR UPDATE" if lock else ""), (run,)).fetchone()
        if row is None:
            raise WorkflowError("Unknown run")
        return row

    def snapshot(self):
        with self.tx(read_only=True) as c:
            rows = [dict(r) for r in c.execute("SELECT id,scenario,state,checkpoint,version,error,created,updated,proposal FROM runs ORDER BY created DESC LIMIT 50")]
            for row in rows:
                row["proposal"] = json.loads(row["proposal"]) if row["proposal"] else None
                row["events"] = [dict(e) for e in c.execute("SELECT kind,detail,at FROM events WHERE run_id=%s ORDER BY id", (row["id"],))]
            return {"runs": rows, "inventory": self._inventory(c),
                    "revision": self._revision(c)}

    def create_run(self, scenario, run=None, *, raw=None, actor="local"):
        if scenario not in SCENARIOS and not (scenario == "ingested" and raw is not None):
            raise WorkflowError("Unknown scenario")
        if scenario in SCENARIOS and raw is not None:
            raise WorkflowError("Scenario and external payload are mutually exclusive")
        run = run or uuid.uuid4().hex[:16]
        if not re.fullmatch(r"[a-f0-9]{16,32}", run):
            raise WorkflowError("Invalid run identifier")
        encoded = encode(raw) if raw is not None else None
        if encoded is not None and len(encoded.encode()) > 128_000:
            raise WorkflowError("Source payload exceeds limit")
        with self.tx() as c:
            now = time.time()
            inserted = c.execute("INSERT INTO runs(id,scenario,state,checkpoint,raw,created,updated) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING RETURNING id",
                      (run, scenario, "running", "fetched" if encoded is not None else "created", encoded, now, now)).fetchone()
            if not inserted:
                old = self._run(c, run)
                if old["scenario"] != scenario or (encoded is not None and old["raw"] != encoded):
                    raise WorkflowError("Run identifier conflict")
                return run
            self._event(c, run, "started", f"Scenario: {scenario}; actor: {actor}")
        return run

    def start(self, scenario):
        run = self.create_run(scenario)
        self.resume(run)
        return run

    def run_state(self, run):
        with self.tx(read_only=True) as c:
            return dict(self._run(c, run, lock=False))

    def resume(self, run):
        # Lock the run row for each state transition; the vendor call runs outside the transaction.
        with self.tx() as c:
            row = self._run(c, run)
            if row["state"] not in ("running", "interrupted"):
                return
            if row["state"] == "interrupted":
                self._event(c, run, "resumed", "Continuing from the durable checkpoint.")
                self._update(c, run, state="running", error=None)
            checkpoint = row["checkpoint"]
            scenario = row["scenario"]
        if checkpoint == "created":
            while True:
                with self.tx() as c:
                    current = self._run(c, run)
                    if current["checkpoint"] != "created" or current["state"] != "running":
                        break
                    c.execute("INSERT INTO fetch_attempts VALUES(%s,0) ON CONFLICT (run_id) DO NOTHING", (run,))
                    attempt = c.execute("SELECT attempts FROM fetch_attempts WHERE run_id=%s", (run,)).fetchone()["attempts"] + 1
                    if attempt > 3:
                        self._update(c, run, state="blocked", error="Persistent retry budget exhausted")
                        self._event(c, run, "blocked", "Persistent retry budget exhausted")
                        return
                    c.execute("UPDATE fetch_attempts SET attempts=%s WHERE run_id=%s", (attempt, run))
                try:
                    raw = (self.source or source_fixture)(scenario, attempt)
                    with self.tx() as c:
                        if self._run(c, run)["checkpoint"] != "created" or c.execute("SELECT attempts FROM fetch_attempts WHERE run_id=%s",(run,)).fetchone()["attempts"] != attempt:
                            break
                        self._update(c, run, raw=encode(raw), checkpoint="fetched")
                        self._event(c, run, "fetched", f"{len(raw) if isinstance(raw, list) else 0} records captured; attempt {attempt}.")
                    break
                except TransientError as exc:
                    with self.tx() as c:
                        self._event(c, run, "retry", f"{exc}; attempt {attempt}/3.")
                    if attempt == 3:
                        self.fail(run, str(exc), attempt=attempt)
                        return
                    self.sleeper(0.06 * 2 ** (attempt - 1))
                except WorkflowError as exc:
                    self.fail(run, str(exc), attempt=attempt)
                    return
        with self.tx() as c:
            row = self._run(c, run)
            if row["state"] != "running":
                return
            if row["checkpoint"] == "fetched":
                revision = self._revision(c, lock=True)
                raw = json.loads(row["raw"])
                expected = {r["sku"] for r in self._inventory(c)}
                valid = candidates(raw, expected)
                if len(valid) != 1:
                    message = "Ambiguous schema mapping; no changes made" if valid else "No safe mapping; no changes made"
                    self._update(c, run, state="blocked", error=message)
                    self._event(c, run, "blocked", message)
                    return
                version, normalized = valid[0]
                self._update(c, run, proposal=encode(normalized), version=version, base_revision=revision)
                if version != "v1":
                    self._event(c, run, "drift", "Expected flat v1 fields; detected reviewed v2 nested mapping.")
                    self._event(c, run, "validated", "Candidate passed SKU identity, unique SKU, integer and range checks.")
                    self._update(c, run, state="review", checkpoint="validated")
                    self._event(c, run, "review", "Awaiting explicit approval before any inventory write.")
                    return
                self._update(c, run, checkpoint="validated")
                self._event(c, run, "validated", "Canonical schema and inventory invariants passed.")
        self._commit(run)

    def approve(self, run):
        with self.tx() as c:
            row = self._run(c, run)
            if row["state"] != "review":
                raise WorkflowError("Run is not awaiting approval")
            self._update(c, run, state="running")
            self._event(c, run, "approved", "Operator approved the reviewed mapping.")
        self._commit(run)

    def reject(self, run):
        with self.tx() as c:
            if self._run(c, run)["state"] != "review":
                raise WorkflowError("Run is not awaiting approval")
            self._update(c, run, state="blocked", error="Operator rejected repair")
            self._event(c, run, "rejected", "No inventory changes made.")

    def fail(self, run, error, *, attempt=None):
        with self.tx() as c:
            row = self._run(c, run)
            if attempt is not None:
                current = c.execute("SELECT attempts FROM fetch_attempts WHERE run_id=%s",(run,)).fetchone()
                if row["state"] != "running" or row["checkpoint"] != "created" or not current or current["attempts"] != attempt:
                    return
            self._update(c, run, state="blocked", error=error)
            self._event(c, run, "blocked", error)

    def _commit(self, run):
        with self.tx() as c:
            row = self._run(c, run)
            if row["state"] != "running" or row["checkpoint"] not in ("validated", "written"):
                return
            current_revision = self._revision(c, lock=True)
            existing = c.execute("SELECT * FROM effects WHERE run_id=%s", (run,)).fetchone()
            if existing is None:
                before = self._inventory(c)
                after = json.loads(row["proposal"])
                if {r["sku"] for r in before} != {r["sku"] for r in after}:
                    self._update(c, run, state="blocked", error="Inventory identity changed before commit")
                    self._event(c, run, "blocked", "Stale proposal; inventory identity changed.")
                    return
                if current_revision != row["base_revision"]:
                    self._update(c, run, state="blocked", error="Stale proposal; inventory revision changed")
                    self._event(c, run, "blocked", "Stale proposal; start a fresh run.")
                    return
                revision = current_revision + 1
                c.cursor().executemany("UPDATE inventory SET price_cents=%s,stock=%s WHERE sku=%s",
                              [(r["price_cents"], r["stock"], r["sku"]) for r in after])
                c.execute("UPDATE meta SET value=%s WHERE key='revision'", (revision,))
                c.execute("INSERT INTO effects(run_id,before_json,after_json,revision) VALUES(%s,%s,%s,%s)",
                          (run, encode(before), encode(after), revision))
                self._event(c, run, "written", f"Inventory transaction committed at revision {revision}.")
                self._update(c, run, checkpoint="written")
                if row["scenario"] == "crash_after_write":
                    self._update(c, run, state="interrupted", error="Simulated interruption after committed write")
                    self._event(c, run, "interrupted", "Effect receipt persisted; resume will not duplicate the write.")
                    return
            else:
                self._event(c, run, "deduplicated", "Existing effect receipt reused; no duplicate write.")
            effect = c.execute("SELECT * FROM effects WHERE run_id=%s", (run,)).fetchone()
            if self._inventory(c) != json.loads(effect["after_json"]):
                self._update(c, run, state="blocked", error="Inventory changed before verification")
                self._event(c, run, "blocked", "Verification conflict; manual review required.")
                return
            self._update(c, run, state="completed", checkpoint="verified", error=None)
            self._event(c, run, "verified", "Stored inventory matches the normalized source.")

    def rollback(self, run):
        with self.tx() as c:
            row = self._run(c, run)
            effect = c.execute("SELECT * FROM effects WHERE run_id=%s", (run,)).fetchone()
            revision = self._revision(c, lock=True)
            if row["state"] != "completed" or effect is None or effect["rolled_back"]:
                raise WorkflowError("Run cannot be rolled back")
            if revision != effect["revision"] or self._inventory(c) != json.loads(effect["after_json"]):
                self._event(c, run, "rollback_conflict", "A later inventory transaction exists.")
                return False
            before = json.loads(effect["before_json"])
            c.cursor().executemany("UPDATE inventory SET price_cents=%s,stock=%s WHERE sku=%s",
                          [(r["price_cents"], r["stock"], r["sku"]) for r in before])
            c.execute("UPDATE meta SET value=value+1 WHERE key='revision'")
            c.execute("UPDATE effects SET rolled_back=1 WHERE run_id=%s", (run,))
            self._update(c, run, state="rolled_back", checkpoint="rolled_back")
            self._event(c, run, "rolled_back", "Previous inventory restored in an atomic transaction.")
            return True
