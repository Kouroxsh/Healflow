# Recovering an inventory workflow from API drift

## Problem

A store imports inventory from a vendor. The vendor changes its response structure while retaining the same inventory meaning. A flat-field integration can fail, retry repeatedly or write incomplete data. Silent corruption is worse than a visible failure.

## Approach

Healflow checkpoints a bounded HTTP response and runs it against reviewed schema mappings. It checks product identity and field constraints, blocks ambiguous or invalid inputs, and requests approval when the schema changes. The operator can inspect proposed price and stock changes before applying them.

The destination write and effect receipt are committed atomically. An injected interruption after that write can be resumed without duplicating the effect. Rollback restores the prior state only when the current revision matches the recorded transaction.

## Evidence

| Check | Observed outcome |
| --- | --- |
| Drift | v2 recognized, inventory unchanged before approval |
| Approval | Normalized inventory matches persisted destination |
| Invalid or ambiguous input | No inventory write |
| HTTP 503 | Two transient retries before successful third attempt |
| Interrupted execution | Reopening the database and resuming leaves revision unchanged |
| Rollback | Prior inventory restored; newer revisions protected |
| Local test suite | 31 tests passed |
| Chromium | Actual review, approval, completion, rollback and mobile layout verified |

The [desktop review screenshot](review-desktop.png), [completed execution](completed-desktop.png) and [mobile capture](review-mobile.png) show the real local control plane. These are sample-data test results, not customer outcomes or measured production savings.

## Commercial extension

A provider-specific implementation can use the same policy-driven repair and audit pattern for catalog sync, inventory feeds or order imports. A real integration requires an authorized sandbox, a stable canonical contract, provider-supported idempotency, operational access controls and validated compensation for remote side effects. This prototype deliberately rejects unknown schema mappings rather than guessing.

## Control plane upgrade (v2)

The integration now exposes authenticated JSON ingestion and asynchronous commands. A separate worker claims durable jobs; the API does not perform side effects synchronously. An operator can submit a feed, while only an admin can approve a repair or authorize rollback. A viewer can inspect runs and metrics. Repeated submissions with the same idempotency key return the existing job; incompatible reuse is rejected.

The new test suite includes concurrent API queue admission/worker claims, command replay after a committed effect, expiry and recovery of worker leases, approval permissions, request-size limits, retry budget persistence and consistent backup. The browser screenshots show the actual FastAPI control plane operating against a separate worker process. These are local results with a sample feed, not a production SLA.
