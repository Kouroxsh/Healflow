"""Every test gets a disposable PostgreSQL schema, never an application database."""
import contextlib
import os
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo


@contextlib.contextmanager
def isolated_database():
    dsn = os.environ.get("HEALFLOW_TEST_DSN")
    if not dsn:
        raise RuntimeError("Set HEALFLOW_TEST_DSN to a dedicated PostgreSQL test database")
    schema = "healflow_test_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(dsn, options="-c search_path=" + schema)
        finally:
            c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
