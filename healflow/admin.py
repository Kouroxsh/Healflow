"""Catalog initialization, schema migration and PostgreSQL backups."""
import argparse
import json
import os
import subprocess
from pathlib import Path

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from .db import database_url, migrate, transaction
from .engine import Engine, CANONICAL, normalize


def initialize_catalog(db, catalog):
    engine = Engine(db)
    rows = normalize(catalog, CANONICAL)
    with engine.tx() as c:
        c.execute("LOCK TABLE runs, jobs IN SHARE ROW EXCLUSIVE MODE")
        if c.execute("SELECT EXISTS(SELECT 1 FROM runs UNION ALL SELECT 1 FROM jobs) AS present").fetchone()["present"]:
            raise RuntimeError("Catalog initialization is only allowed before the first run or job")
        c.execute("DELETE FROM inventory")
        c.cursor().executemany("INSERT INTO inventory(sku,price_cents,stock) VALUES(%s,%s,%s)",
                               [(r["sku"], r["price_cents"], r["stock"]) for r in rows])


def backup(db, target):
    dsn = database_url(db)
    with transaction(dsn, read_only=True) as c:
        schema = c.execute("SELECT current_schema() AS name").fetchone()["name"]
    params = conninfo_to_dict(dsn)
    password = params.pop("password", None)
    env = dict(os.environ)
    if password is not None:
        env["PGPASSWORD"] = password
    destination = Path(target)
    with destination.open("xb") as out:
        try:
            subprocess.run(["pg_dump", "--format=custom", "--no-password", "--schema", schema,
                            "--dbname", make_conninfo(**params)], stdout=out, env=env, check=True)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn")
    sub = parser.add_subparsers(dest="action", required=True)
    init = sub.add_parser("init-catalog")
    init.add_argument("json_file")
    b = sub.add_parser("backup")
    b.add_argument("output")
    sub.add_parser("migrate")
    args = parser.parse_args()
    dsn = database_url(args.dsn)
    if args.action == "init-catalog":
        initialize_catalog(dsn, json.loads(Path(args.json_file).read_text()))
    elif args.action == "backup":
        backup(dsn, args.output)
    else:
        migrate(dsn)


if __name__ == "__main__":
    main()
