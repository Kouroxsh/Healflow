# Deployment and operations

## Requirements

Python 3.12, PostgreSQL 16+, separate API and worker processes, and three independently generated credentials. The Docker configuration is provided as a deployment recipe; see the verification section in the README for what was actually executed.

The API binds to loopback by default in the local instructions. For network access run it behind a TLS reverse proxy, authenticate administrative access, restrict the network to trusted users, configure HEALFLOW_HOSTS to your exact hostnames, and apply reverse-proxy connection and anonymous request limits. Keep the database on a private network; do not expose port 5432 publicly or publish the local demo server. Use TLS with certificate verification for remote database connections.

## Initialize

For a non-demo workflow, create a JSON canonical catalog with all approved SKUs, e.g.:

```json
[{"sku":"PART-01","price_cents":1299,"stock":10}]
```

Set `HEALFLOW_DATABASE_URL` to a dedicated PostgreSQL database before starting the API and worker:

```sh
python -m healflow.admin init-catalog catalog.json
```

The catalog can only be initialized before any run or job. The built-in three sample products are used if the catalog is not explicitly initialized. No automatic SKU creation/removal occurs.

## Credentials and service

Generate distinct high-entropy keys locally with Python's secrets module. Keep them out of source, logs and screenshots; supply them as environment variables from your deployment secret store.

```sh
export HEALFLOW_ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_OPERATOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_VIEWER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_DATABASE_URL="postgresql://healflow:YOUR_PASSWORD@127.0.0.1:5432/healflow"
python -m healflow.admin migrate
python -m uvicorn healflow.api:create_app --factory --host 127.0.0.1 --port 8080
```

In a second terminal with the same database connection string:

```sh
python -m healflow.worker
```

The worker needs no API keys. For Compose, generate a URL-safe password and point both application services to the internal database hostname:

```sh
export HEALFLOW_POSTGRES_PASSWORD="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_DATABASE_URL="postgresql://healflow:${HEALFLOW_POSTGRES_PASSWORD}@db:5432/healflow"
docker compose up --build
```

Persist these credentials in your secret store; regenerating the password will not change an initialized PostgreSQL volume. Compose stores database files in the named volume, exposes only the API on host loopback, and waits for database health before launching the API and worker. Multiple workers can claim distinct eligible commands concurrently. To initialize a custom catalog, start only `db`, then run `docker compose run --rm -v "$PWD/catalog.json:/tmp/catalog.json:ro" worker python -m healflow.admin init-catalog /tmp/catalog.json` before admitting commands.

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
- Stop admission and workers before planned maintenance. With a compatible PostgreSQL client installed, use `python -m healflow.admin backup backup.dump` for a consistent custom-format archive of the application schema. Protect it like the source database. Check it with `pg_restore --list backup.dump`; restore to an empty dedicated database with `pg_restore --exit-on-error --no-owner --no-acl --dbname="$RESTORE_DSN" backup.dump`. Verify inventory, revision and job journal before reconnecting services. Never restore over a live database.

## Scope of deployment

Single tenancy; three role credentials rather than individual user identities. PostgreSQL transactions and row-level locking; availability depends on the database deployment. No outbound production provider connector, no arbitrary AI-generated code execution, no high-availability claim. Authorized external data can be pushed into the authenticated API; a real downstream integration needs provider idempotency, compensation and separate sandbox validation. Configure TLS and secret rotation externally before permitting remote use. The queue retains job records; plan retention and backups before sustained real traffic.

## Upgrading from the file-based release

The PostgreSQL release installs a new schema. It does not import historical data from the previous database file. Keep any existing database file offline and arrange a separately verified data transfer before switching a deployment with historical records.
