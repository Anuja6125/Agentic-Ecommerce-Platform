# Beckn v1.2.0 Protocol Lifecycle & State Machine

## Supported Operations & Callbacks

| # | Outbound Action | Inbound Callback | Purpose |
|---|---|---|---|
| 1 | `search` | `on_search` | Broadcast intent across ONDC sellers and normalize point-in-time offers (never reserves inventory). |
| 2 | `select` | `on_select` | Request seller-specific quotes, revalidate live PostgreSQL price/stock/GST/shipping, detect drift. |
| 3 | `init` | `on_init` | Lock billing/fulfillment terms and compute deterministic Decimal INR grand total before confirmation. |
| 4 | `confirm` | `on_confirm` | Requires explicit `USER` confirmation + idempotency key; captures sandbox payment & materializes parent `Order` + per-seller `MerchantFulfillmentGroup`s. |
| 5 | `status` | `on_status` | Poll seller fulfillment state and synchronize child fulfillment group + parent order status aggregation. |
| 6 | `update` | `on_update` | Send post-order fulfillment/billing updates to a seller BPP. |
| 7 | `cancel` | `on_cancel` | Cancel one seller fulfillment group (partial cancel) or full order; release inventory and re-aggregate parent order status. |

## State Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> SEARCH_SENT
    SEARCH_SENT --> SEARCH_RECEIVED : Valid on_search
    SEARCH_SENT --> PARTIALLY_FAILED : Partial seller error/timeout
    SEARCH_SENT --> FAILED : All sellers failed
    SEARCH_RECEIVED --> SELECT_SENT : POST /select
    SELECT_SENT --> SELECT_RECEIVED : Valid on_select
    SELECT_SENT --> PARTIALLY_FAILED : One seller failed/timed out
    SELECT_RECEIVED --> INIT_SENT : POST /init
    INIT_SENT --> INIT_RECEIVED : Valid on_init
    INIT_RECEIVED --> CONFIRM_SENT : Explicit USER POST /confirm
    CONFIRM_SENT --> CONFIRM_RECEIVED : Verified on_confirm -> Order Created
    CONFIRM_RECEIVED --> STATUS_CHECKED : on_status / partial on_cancel
    CONFIRM_RECEIVED --> UPDATE_SENT : POST /update
    CONFIRM_RECEIVED --> CANCELLED : All seller groups cancelled
    STATUS_CHECKED --> CANCELLED : All seller groups cancelled
```

## Out-of-Order & Parent Aggregation Rules

- **Out-of-Order Callback Protection**: Each callback checks `CALLBACK_REQUIRED_STATES`. For example, an `on_confirm` received while the transaction is still in `SEARCH_RECEIVED` is rejected with `NACK` (`OUT_OF_ORDER_CALLBACK`) and written to `ondc_dead_letters`.
- **Parent Order Aggregation**: The parent `Order.status` is never marked `DELIVERED` until **every active (non-cancelled)** seller `MerchantFulfillmentGroup` reaches `DELIVERED`. Cancelling one seller while another remains active leaves the parent order active according to the remaining seller's fulfillment state.
