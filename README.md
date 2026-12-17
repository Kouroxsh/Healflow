# Healflow

A self-healing inventory workflow control plane with bounded schema repair, approval gates, durable command execution and transactional recovery.

![Healflow runs in the light theme, captured from the running control plane](docs/control-runs.png)

[Dark theme](docs/control-dark.png) · [Execution detail and JSON diff](docs/control-review.png) · [Mobile](docs/control-mobile.png) · [Case study](docs/CASE_STUDY.md) · [Deployment and operations](docs/DEPLOYMENT.md)

## Control plane (v2)

- Authenticated FastAPI service, OpenAPI contract, admin/operator/viewer roles, mandatory idempotency keys and bounded request/rate limits.
- Independent worker processes with a durable SQLite command queue, lease reclamation, bounded attempts and dead-job visibility.
- Real JSON feed ingestion; schema validation and approval gates protect the destination catalog. Optional local HTTP fault scenarios are disabled by default.
- Durable source retry budget, effect receipts and revision-guarded rollback. Audit trail and protected Prometheus-format queue metrics.
- Non-root Docker image and Compose deployment with a persistent local volume and loopback port binding.

Install the verified dependencies and configure three distinct credentials:

```sh
python -m pip install -r requirements-dev.txt
export HEALFLOW_ADMIN_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_OPERATOR_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_VIEWER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(36))')"
export HEALFLOW_ENABLE_DEMO=1  # only for an isolated demonstration
python -m uvicorn healflow.api:create_app --factory --host 127.0.0.1 --port 8080
```

In another terminal from this directory run `python -m healflow.worker`. Open <http://127.0.0.1:8080> and enter a configured role key. See the [deployment guide](docs/DEPLOYMENT.md) for catalog initialization, API requests, backup, monitoring and security boundaries.

```sh
python -m unittest discover -v
```

**Verification:** 54 automated tests passed locally, including authorization, payload limits, idempotency conflicts, concurrent claim and submission, expired lease recovery after a committed effect, persisted retry budget, and backup. [Test log](docs/test-results-v2.txt). Chromium exercised the actual ASGI service and independent worker, including independent run detail, filtering, search, JSON and table diffs, both color themes, mobile layout, and approval/rollback. Docker build and remote CI are separately configured, not verified locally.

This is a single-node deployable control-plane reference, not a validated production customer deployment. Role keys are shared credentials, SQLite is local, the catalog is bounded and repair mappings are reviewed. TLS, individual identities, high availability, production external connectors, load/security testing and deployment validation remain adoption requirements. No real provider credentials are included.

---

## Standalone local demo (v1)

Python 3.11+.

```sh
python -m healflow.server --db healflow.db --port 8080
```

Open <http://127.0.0.1:8080>. Select **Schema drift**, run the workflow, review the proposed inventory changes and approve the repair. Try rolling back the completed operation.

The control plane and simulated vendor both bind to loopback. Use a fresh database for a clean demo.

```sh
python -m unittest discover -v
```

## Break the workflow

| Scenario | Expected behavior |
| --- | --- |
| Healthy source | Validate, apply and verify inventory |
| Schema drift | Recognize the reviewed nested-field mapping, show a preview, await approval |
| Transient vendor error | Retry actual local HTTP 503 responses, with a bounded backoff |
| Ambiguous mapping | Block the run without writing |
| Invalid field value | Reject the candidate without writing |
| Interrupted after write | Resume from the persisted receipt and avoid applying the same effect twice |

## Design

```mermaid
flowchart LR
    V[Local HTTP vendor] --> F[Fetch and checkpoint]
    F --> C[Validate known mappings]
    C -->|Ambiguous or invalid| B[Block]
    C -->|Schema drift| A[Operator review]
    C -->|Canonical| W[Atomic inventory write]
    A -->|Approve| W
    A -->|Reject| B
    W --> R[Persist effect receipt]
    R --> P[Verify destination]
    P -->|Revision unchanged| U[Optional rollback]
    R -->|Interrupted| S[Resume using receipt]
    S --> P
```

- A versioned allowlist defines two compatible schemas. Candidate validation checks identity, uniqueness, integer types and bounded values.
- Approval is mandatory for a schema change. An inventory revision guard blocks stale proposals and rollback conflicts.
- An atomic SQLite transaction saves each effect and its before/after state. Resuming the same run reuses that receipt instead of performing a second write.
- Events record retry, validation, approval, application, verification and rollback decisions.
- The demo HTTP server requires a same-origin session token for mutations, validates the host, sets a restrictive content security policy and binds only to localhost.

## Verification

The original 31 engine and local HTTP tests passed locally, including HTTP vendor errors, HTTP control-plane authorization, invalid and ambiguous schemas, approval, restart/resume, duplicate-write prevention, stale changes and rollback conflicts. [Recorded test output](docs/test-results.txt).

The actual dashboard was also exercised in Chromium: run a schema drift scenario, approve, verify, roll back and check a 390px mobile viewport. Optional screenshot reproduction:

```sh
python -m pip install playwright
python -m playwright install chromium
PYTHONPATH=. python scripts/capture.py
```

## Boundaries

This is a local, single-operator demonstration, not production SaaS. Vendor behavior and inventory are synthetic; the HTTP transport and persistence are real. Repairs are deterministic and limited to reviewed mappings, not arbitrary AI-generated code. The interruption is injected after a committed transaction; the restart test reopens SQLite. The inventory and effect receipt share one database, so the exactly-once effect property does not extend to an unrelated remote store.

Production adoption would require provider-specific integration and idempotency, durable worker leases, persistent retry budgets, authentication/authorization, audit retention, concurrency/load testing and managed deployment. No real customer or provider account has been connected.
