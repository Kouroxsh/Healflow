"""PostgreSQL transactions and versioned, transactional schema migrations."""
from __future__ import annotations

import contextlib
import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row


def database_url(value=None):
    dsn = value or os.environ.get("HEALFLOW_DATABASE_URL")
    if not dsn:
        raise RuntimeError("Set HEALFLOW_DATABASE_URL to a PostgreSQL connection string")
    return str(dsn)


def connect(dsn):
    return psycopg.connect(dsn, row_factory=dict_row, connect_timeout=5)


@contextlib.contextmanager
def transaction(dsn, *, read_only=False):
    with connect(dsn) as c:
        if read_only:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield c


def migrate(dsn):
    with transaction(dsn) as c:
        # Distinct schemas can migrate independently; concurrent starts on the same
        # schema cannot apply the same migration twice.
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || ':healflow:migrations', 0))")
        c.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        installed = {r["version"] for r in c.execute("SELECT version FROM schema_migrations")}
        for path in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
            if path.name not in installed:
                c.execute(path.read_text())
                c.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (path.name,))
