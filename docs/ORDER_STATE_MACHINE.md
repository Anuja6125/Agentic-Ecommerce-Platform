# Order & Shipment State Machine

## 1. Supported Lifecycle Events (14 Events)

Every tracking event is recorded append-only in `order_tracking_events` with `event_source`, `occurred_at`, `reference_id`, `simulated`, and optional `idempotency_key`:

1. `ORDER_CONFIRMED`
2. `PROCESSING`
3. `PACKED`
4. `DISPATCHED`
5. `OUT_FOR_DELIVERY`
6. `DELIVERED`
7. `DELIVERY_FAILED`
8. `CANCELLED`
9. `RETURN_REQUESTED`
10. `RETURN_PICKUP_SCHEDULED`
11. `RETURN_IN_TRANSIT`
12. `RETURN_RECEIVED`
13. `REFUND_INITIATED`
14. `REFUNDED`

## 2. Deterministic Transition Matrix

Transitions are validated strictly in `PostPurchaseService.ingest_tracking_event` against `ALLOWED_TRACKING_TRANSITIONS`. Any invalid or out-of-order transition (for example, `ORDER_CONFIRMED -> DELIVERED` or `DELIVERED -> CANCELLED`) is rejected with `409 Conflict` (`error_code = INVALID_STATE_TRANSITION`).

```mermaid
stateDiagram-v2
    [*] --> ORDER_CONFIRMED
    ORDER_CONFIRMED --> PROCESSING
    ORDER_CONFIRMED --> PACKED
    ORDER_CONFIRMED --> DISPATCHED
    ORDER_CONFIRMED --> CANCELLED
    PROCESSING --> PACKED
    PROCESSING --> DISPATCHED
    PROCESSING --> CANCELLED
    PACKED --> DISPATCHED
    PACKED --> CANCELLED
    DISPATCHED --> OUT_FOR_DELIVERY
    DISPATCHED --> DELIVERED
    DISPATCHED --> DELIVERY_FAILED
    OUT_FOR_DELIVERY --> DELIVERED
    OUT_FOR_DELIVERY --> DELIVERY_FAILED
    DELIVERY_FAILED --> OUT_FOR_DELIVERY
    DELIVERY_FAILED --> DELIVERED
    DELIVERY_FAILED --> CANCELLED
    DELIVERY_FAILED --> RETURN_REQUESTED
    DELIVERED --> RETURN_REQUESTED
    CANCELLED --> REFUND_INITIATED
    CANCELLED --> REFUNDED
    RETURN_REQUESTED --> RETURN_PICKUP_SCHEDULED
    RETURN_REQUESTED --> REFUND_INITIATED
    RETURN_PICKUP_SCHEDULED --> RETURN_IN_TRANSIT
    RETURN_IN_TRANSIT --> RETURN_RECEIVED
    RETURN_RECEIVED --> REFUND_INITIATED
    RETURN_RECEIVED --> REFUNDED
    REFUND_INITIATED --> REFUNDED
    REFUNDED --> [*]
```

## 3. Multi-Merchant Shipment Derivation

Orders spanning multiple merchants own independent `Shipment` rows:

- Shipment-scoped events (`PACKED`, `DISPATCHED`, `OUT_FOR_DELIVERY`, `DELIVERED`, `DELIVERY_FAILED`) require `shipment_id` whenever an order has more than one shipment (`422 SHIPMENT_ID_REQUIRED` if omitted).
- Each shipment enforces its own forward transition sequence independently.
- Master `Order.status` is derived deterministically from all shipments:
  - `DELIVERED` only when **all** shipments reach `DELIVERED`.
  - `OUT_FOR_DELIVERY` when any shipment is `OUT_FOR_DELIVERY` and not all are delivered.
  - `SHIPPED` when at least one shipment is `DISPATCHED`, `IN_TRANSIT`, `DELIVERED`, or `FAILED`.

## 4. Protected Event Ingestion

`POST /api/v1/orders/{order_id}/tracking/events` and `POST /api/v1/returns/{return_id}/pickup/events` require a valid `X-Internal-API-Key` header matching `Settings.internal_tracking_api_key`, returning `401 INTERNAL_API_KEY_INVALID` otherwise.
