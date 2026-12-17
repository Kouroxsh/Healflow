# Healflow

Healflow imports inventory feeds and recovers from known API schema changes. It validates records before writing them, asks for approval when a mapping changes, and records the result of each write so an interrupted run can resume without applying it twice.

![Runs dashboard](docs/control-runs.png)

[Dark theme](docs/control-dark.png) · [Run detail](docs/control-review.png) · [Mobile](docs/control-mobile.png)

## Run locally

Requires Python 3.12 and PostgreSQL 16 or newer. This setup uses a local vendor simulator and a sample catalog.

```sh
python -m pip install -r requirements.txt

# Use a dedicated database and role created in PostgreSQL.
export HEALFLOW_DATABASE_URL="postgresql://healflow:YOUR_PASSWORD@127.0.0.1:5432/healflow"
python -m healflow.admin migrate

export HEALFLOW_ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_OPERATOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_VIEWER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_ENABLE_DEMO=1

python -m uvicorn healflow.api:create_app --factory --host 127.0.0.1 --port 8080
```

Start the worker in a second terminal from the repository root with the same `HEALFLOW_DATABASE_URL`:

```sh
python -m healflow.worker
```

Open [localhost:8080](http://127.0.0.1:8080) and enter the value of `HEALFLOW_ADMIN_KEY` from the first terminal. Select **New run → Schema drift** to inspect the proposed inventory changes, approve the repair and roll it back.

The API and worker share a PostgreSQL database. Schema migrations are versioned and applied transactionally. Use a separate database for the demo catalog.

## How it works

The FastAPI service accepts feeds and commands, then stores them in a PostgreSQL queue. Workers claim jobs under a 60-second lease using row locks and `SKIP LOCKED`. Repeated requests are deduplicated by idempotency key.

The workflow engine supports two reviewed inventory schemas. Invalid or ambiguous records are blocked; a changed mapping requires admin approval. Inventory updates and their receipts are written in one transaction. Rollback checks the inventory revision before restoring the previous values.

| Fault | Behavior |
| --- | --- |
| HTTP 503 | At most three fetch attempts |
| Schema drift | Validate a known mapping and request approval |
| Ambiguous or invalid input | Stop without writing inventory |
| Interruption after write | Resume using the saved receipt |
| Concurrent inventory change | Block stale proposals and rollback conflicts |

The API exposes role-based access, feed ingestion, run commands and queue metrics. Its contract is available at `/openapi.json`.

## Source layout

| Path | Responsibility |
| --- | --- |
| `healflow/api.py` | HTTP API, authentication and permissions |
| `healflow/db.py`, `healflow/migrations/` | PostgreSQL connections and versioned schema |
| `healflow/queue.py` | Job leases, idempotency and retries |
| `healflow/worker.py` | Command execution |
| `healflow/engine.py` | Schema validation, checkpoints and inventory transactions |
| `healflow/static/` | Control plane |
| `tests/` | Engine, worker and HTTP tests |

## Tests

```sh
python -m pip install -r requirements-dev.txt
# A dedicated test database, with a matching pg_dump / pg_restore client.
export HEALFLOW_TEST_DSN="postgresql://healflow:YOUR_PASSWORD@127.0.0.1:5432/healflow_test"
python -m unittest discover -v
```

58 tests passed against PostgreSQL 17.12, including concurrent claims, rate limits, migrations, and inventory revision conflicts. See the [test output](docs/test-results-postgresql.txt). Earlier browser captures show the control-plane interface.

## Deployment

- [Configuration, API examples and recovery](docs/DEPLOYMENT.md)
- [Inventory recovery case study](docs/CASE_STUDY.md)

The API and workers share PostgreSQL and role keys. Repairs use reviewed mappings, not generated code. Write deduplication is scoped to a run in the local database, not external services. Docker and CI are configured; production deployment and real provider integration have not been verified.
