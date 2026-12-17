# Single-node deployment and operations

## Requirements

Python 3.12, a local persistent disk, separate API and worker processes, and three independently generated credentials. The Docker configuration is provided as a deployment recipe; see the verification section in the README for what was actually executed.

The API binds to loopback by default in the local instructions. For network access run it behind a TLS reverse proxy, authenticate administrative access, restrict the network to trusted users, configure HEALFLOW_HOSTS to your exact hostnames, and apply reverse-proxy connection and anonymous request limits. Do not mount the SQLite database on a network filesystem or publish the local demo server.

## Initialize

For a non-demo workflow, create a JSON canonical catalog with all approved SKUs, e.g.:

```json
[{"sku":"PART-01","price_cents":1299,"stock":10}]
```

Before starting the API and worker on a fresh database:

```sh
python -m healflow.admin --db healflow.db init-catalog catalog.json
```

The catalog can only be initialized before any run or job. The built-in three sample products are used if the catalog is not explicitly initialized. No automatic SKU creation/removal occurs.

## Credentials and service

Generate distinct high-entropy keys locally with Python's secrets module. Keep them out of source, logs and screenshots; supply them as environment variables from your deployment secret store.

```sh
export HEALFLOW_ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_OPERATOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_VIEWER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_DB="$PWD/healflow.db"
python -m uvicorn healflow.api:create_app --factory --host 127.0.0.1 --port 8080
```

In a second terminal with the same database path:

```sh
python -m healflow.worker
```

The worker needs no API keys. For a containerized test use the environment above and `docker compose up --build`. The named volume belongs to the container user; the API port maps only to host loopback. For a preinitialized production catalog, initialize the container volume with the admin command before starting the services. Use a single host and local volume.

## API example

Submit an authorized source feed using the configured operator key. Idempotency keys identify the logical request: reuse the same key when retrying, not for a different payload.

```sh
curl -X POST http://127.0.0.1:8080/v1/feeds \
  -H "Authorization: Bearer $HEALFLOW_OPERATOR_KEY" \
  -H "Idempotency-Key: inventory-cycle-0001" \
  -H "Content-Type: application/json" \
  -d '{"records":[{"sku":"PART-01","price_cents":1399,"stock":12}]}'
```

The result is a job ID and run ID. Poll `GET /v1/jobs/{job_id}`; inspect run state via `GET /v1/state`. A changed schema enters review; an admin can submit `POST /v1/runs/{run_id}/commands` with `{"action":"approve"}` and an independent idempotency key. A completed queue command means it executed, not necessarily that the inventory run succeeded: check the run state. The API publishes its schema at `/openapi.json`.

## Recovery and alerts

- Monitor /healthz (process) and /readyz (database connectivity, not worker readiness).
- Scrape /metrics with a viewer Bearer key. Alert on growing queued or dead jobs, and externally monitor worker process liveness.
- A worker claims a command under a 60-second lease. If the process disappears, another worker can reclaim it. At most three claims are allowed. The local inventory effect receipt prevents duplicate committed writes for the same run.
- Dead commands remain available for inspection; do not blindly replay a failed approval or rollback. Review inventory revision and the event journal, then submit an appropriate new command.
- Bounded source retry counts survive process restart. The worker does not renew leases; keep jobs within the time budget. Lease tokens fence queue acknowledgements, not arbitrary external effects.
- Stop admission and workers before planned maintenance. Use `python -m healflow.admin --db healflow.db backup backup.db` for a consistent SQLite backup. Protect it like the source database. Stop services before restoring a tested backup to the original path; restore the corresponding application version, and start the worker only after checking the integrity and job journal.

## Scope of deployment

Single tenancy on one machine; three role credentials rather than individual user identities. Local SQLite transactions, not a distributed database. No outbound production provider connector, no arbitrary AI-generated code execution, no high-availability claim. Authorized external data can be pushed into the authenticated API; a real downstream integration needs provider idempotency, compensation and separate sandbox validation. Configure TLS and secret rotation externally before permitting remote use. The queue retains job records; plan retention and backups before sustained real traffic.
