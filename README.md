# Healflow

A self-healing inventory workflow that detects API schema drift, validates a bounded repair, and resumes without duplicating a committed write.

Healflow is a working portfolio project: a Python engine, SQLite audit journal, isolated HTTP vendor simulator and browser control plane. It does not need an LLM, API token, cloud account or third-party dependency.

![Healflow running locally — review pending after a detected schema change](docs/review-desktop.png)

[Completed execution](docs/completed-desktop.png) · [Mobile screenshot](docs/review-mobile.png) · [Case study](docs/CASE_STUDY.md)

## Run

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

31 automated tests passed locally, including HTTP vendor errors, HTTP control-plane authorization, invalid and ambiguous schemas, approval, restart/resume, duplicate-write prevention, stale changes and rollback conflicts. [Recorded test output](docs/test-results.txt).

The actual dashboard was also exercised in Chromium: run a schema drift scenario, approve, verify, roll back and check a 390px mobile viewport. Optional screenshot reproduction:

```sh
python -m pip install playwright
python -m playwright install chromium
PYTHONPATH=. python scripts/capture.py
```

## Boundaries

This is a local, single-operator demonstration, not production SaaS. Vendor behavior and inventory are synthetic; the HTTP transport and persistence are real. Repairs are deterministic and limited to reviewed mappings, not arbitrary AI-generated code. The interruption is injected after a committed transaction; the restart test reopens SQLite. The inventory and effect receipt share one database, so the exactly-once effect property does not extend to an unrelated remote store.

Production adoption would require provider-specific integration and idempotency, durable worker leases, persistent retry budgets, authentication/authorization, audit retention, concurrency/load testing and managed deployment. No real customer or provider account has been connected.
