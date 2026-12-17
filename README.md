# Healflow

Healflow imports inventory feeds and recovers from known API schema changes. It validates records before writing them, asks for approval when a mapping changes, and records the result of each write so an interrupted run can resume without applying it twice.

![Runs dashboard](docs/control-runs.png)

[Dark theme](docs/control-dark.png) · [Run detail](docs/control-review.png) · [Mobile](docs/control-mobile.png)

## Run locally

Requires Python 3.12. This setup uses a local vendor simulator and a sample catalog.

```sh
python -m pip install -r requirements.txt

export HEALFLOW_ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_OPERATOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_VIEWER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_ENABLE_DEMO=1

python -m uvicorn healflow.api:create_app --factory --host 127.0.0.1 --port 8080
```

Start the worker in a second terminal from the repository root:

```sh
python -m healflow.worker
```

Open [localhost:8080](http://127.0.0.1:8080) and enter the value of `HEALFLOW_ADMIN_KEY` from the first terminal. Select **New run → Schema drift** to inspect the proposed inventory changes, approve the repair and roll it back.

The API defaults to `healflow.db` in the working directory. Both processes must use the same local database. Use a fresh database to reset the sample catalog.

## How it works

The FastAPI service accepts feeds and commands, then puts them in a SQLite queue. A separate worker claims jobs under a 60-second lease. Repeated requests are deduplicated by idempotency key.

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
| `healflow/queue.py` | Job leases, idempotency and retries |
| `healflow/worker.py` | Command execution |
| `healflow/engine.py` | Schema validation, checkpoints and inventory transactions |
| `healflow/static/` | Control plane |
| `tests/` | Engine, worker and HTTP tests |

## Tests

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -v
```

54 tests passed locally. Chromium also exercised the control plane against the API and worker, including approval, rollback, filtering, navigation, both themes and mobile layout. See the [test output](docs/test-results-v2.txt).

## Deployment

- [Configuration, API examples and recovery](docs/DEPLOYMENT.md)
- [Inventory recovery case study](docs/CASE_STUDY.md)

The project runs on one host with SQLite and shared role keys. Repairs use reviewed mappings, not generated code. Write deduplication is scoped to a run in the local database, not external services. Docker and CI are configured; production deployment and real provider integration have not been verified.
