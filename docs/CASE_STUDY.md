# Recovering an inventory import

A vendor changes the structure of its inventory response. A client expecting flat fields can fail or silently import incorrect quantities.

Healflow captures the response, checks reviewed mappings against the catalog and rejects ambiguous or invalid values. A valid schema change is held for an admin to inspect before any inventory write.

## Example

The simulator changes flat fields into nested fields:

| Canonical field | Original path | New path |
| --- | --- | --- |
| SKU | `sku` | `product.code` |
| Price in cents | `price_cents` | `pricing.amount_cents` |
| Stock | `stock` | `inventory.available` |

Both mappings are defined in the engine. A new arbitrary schema is not inferred.

![Repair awaiting approval](control-review.png)

The update and its receipt are committed together. An interruption after the transaction can be recovered by reusing the receipt. Rollback restores the prior inventory only if no newer revision has been written.

## Local verification

| Scenario | Observed result |
| --- | --- |
| Schema drift | Inventory unchanged until approval |
| Approval | Normalized records match the saved inventory |
| Invalid or ambiguous input | No inventory write |
| HTTP 503 | Two retries, then successful third attempt |
| Interrupted execution | Resume leaves the inventory revision unchanged |
| Rollback | Prior values restored; newer revisions protected |

[58 automated tests](test-results-postgresql.txt) cover the engine and control plane, including authorization, concurrent queue claims, duplicate requests and recovery after a committed effect. The [rollback screenshot](control-rollback.png) and [mobile capture](control-mobile-detail.png) show the running application.

The data is simulated. The HTTP transport, PostgreSQL queue and database transactions are real. No customer deployment or savings are claimed.
