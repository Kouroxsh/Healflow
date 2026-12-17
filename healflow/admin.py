"""Offline administration: initialize catalog before first run; take consistent backups."""
import argparse
import contextlib
import json
import sqlite3
from pathlib import Path
from .engine import Engine, CANONICAL, normalize


def initialize_catalog(db, catalog):
    engine=Engine(db)
    rows=normalize(catalog,CANONICAL)
    with engine.tx() as c:
        if c.execute("SELECT COUNT(*) FROM runs").fetchone()[0]:
            raise RuntimeError("Catalog initialization is only allowed before the first run")
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone() and c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]:
            raise RuntimeError("Catalog initialization is only allowed before any job")
        c.execute("DELETE FROM inventory")
        c.executemany("INSERT INTO inventory(sku,price_cents,stock) VALUES(?,?,?)",
                      [(r["sku"],r["price_cents"],r["stock"]) for r in rows])


def backup(db,target):
    # Exclusive creation avoids overwriting an existing backup.
    destination=Path(target)
    if not Path(db).is_file():
        raise FileNotFoundError(db)
    with destination.open("xb"):
        pass
    try:
        with contextlib.closing(sqlite3.connect(db)) as src, contextlib.closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                raise RuntimeError("Backup integrity check failed")
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",required=True)
    sub=parser.add_subparsers(dest="action",required=True)
    init=sub.add_parser("init-catalog"); init.add_argument("json_file")
    b=sub.add_parser("backup"); b.add_argument("output")
    args=parser.parse_args()
    if args.action=="init-catalog":
        initialize_catalog(args.db,json.loads(Path(args.json_file).read_text()))
    elif args.action=="backup":
        backup(args.db,args.output)


if __name__=="__main__":
    main()
