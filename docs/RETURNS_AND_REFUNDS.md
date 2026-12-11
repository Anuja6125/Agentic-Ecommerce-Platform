# Cancellations, Returns, Exchanges & Deterministic Refund Engine

## 1. Deterministic Cancellation Workflow

Endpoint: `POST /api/v1/orders/{order_id}/cancel` (and pre-check `GET /api/v1/orders/{order_id}/cancel-eligibility`)

- **Ownership**: Strict `order.user_id == req.user_id` verification (`403 ORDER_OWNERSHIP_DENIED` otherwise).
- **Concurrency Safety**: Acquires `SELECT ... FOR UPDATE` on the `Order` row and every affected `Inventory` row. Concurrent duplicate cancellations serialize cleanly — the second either replays idempotently (if matching `idempotency_key`) or fails with `409 ORDER_ALREADY_CANCELLED`.
- **Eligibility**: Allowed only when order status is in `{CREATED, PAYMENT_PENDING, CONFIRMED, PROCESSING}` and targeted merchant shipments have not been dispatched (`DISPATCHED`, `IN_TRANSIT`, `OUT_FOR_DELIVERY`, `DELIVERED`).
- **Scope**: Supports both full order cancellation and partial item-level cancellation (`order_item_ids`).
- **Inventory Release**: Restores `Inventory.available_quantity += item.quantity` atomically for each cancelled item.
- **No Silent Refund**: Cancellation NEVER marks a payment or order as `REFUNDED`. It returns `payment_refunded: false` and the deterministically calculated `refundable_amount` in `Decimal` INR so refunds flow through the Refund Engine.

## 2. Returns & Exchanges Workflow

Endpoints:
- `GET /api/v1/orders/{order_id}/return-eligibility`
- `POST /api/v1/orders/{order_id}/returns`
- `GET /api/v1/orders/{order_id}/returns` & `GET /api/v1/returns/{return_id}`
- `POST /api/v1/returns/{return_id}/approve` & `POST /api/v1/returns/{return_id}/reject`
- `POST /api/v1/returns/{return_id}/pickup/events`

Policy rules:
- Order must be `DELIVERED` (or `RETURN_REQUESTED` for remaining unreturned items/units).
- Product policy override (`Product.metadata_json["returnable"] == False` or `return_window_days == 0`) blocks returns.
- Window precedence: `Product.metadata_json["return_window_days"]` -> `MerchantSetting.return_window_days` -> `Settings.default_return_window_days` (default `7` days).
- Supported reason codes: `DAMAGED`, `DEFECTIVE`, `WRONG_ITEM`, `SIZE_ISSUE`, `NOT_AS_DESCRIBED`, `OTHER`.
- Supports partial quantities across multiple return requests without exceeding purchased quantity.
- **Exchange Requests**: Validates replacement `ProductVariant` exists and has `Inventory.available_quantity >= quantity` (`409 REPLACEMENT_OUT_OF_STOCK` if unavailable). Explicitly preserves `replacement_order_id = None` with a clear disclosure until a replacement order is actually created.
- **Reverse Pickup**: Approval schedules a simulated pickup via `LocalReversePickupSimulator` (`SIMREV-*`), progressing `REQUESTED -> PICKUP_SCHEDULED -> PICKED_UP -> RECEIVED`.

## 3. Deterministic Refund Engine & Governance

Endpoints:
- `POST /api/v1/orders/{order_id}/refunds`
- `GET /api/v1/orders/{order_id}/refunds` & `GET /api/v1/refunds/{refund_id}`
- `POST /api/v1/refunds/{refund_id}/approve`
- `POST /api/v1/refunds/{refund_id}/webhooks`

Financial & governance invariants:
- **Exact `Decimal` INR Math**: All amounts quantized to `0.01` (`ROUND_HALF_UP`).
- **Captured Payment Ceiling**: Locks `Payment` row (`FOR UPDATE`) and enforces `already_refunded + requested_amount <= payment.amount` (`422 REFUND_EXCEEDS_CAPTURED_AMOUNT` on violation).
- **Idempotency**: Enforced via unique `Refund.idempotency_key`.
- **Approval Governance**:
  - Auto-approved up to `Settings.refund_auto_approve_limit_inr` (default **₹5,000.00**).
  - Above ₹5,000.00 -> `requires_human_approval = True`, `approval_status = PENDING_HUMAN_APPROVAL`, `status = REQUESTED`, and an automatic `HIGH` priority `SupportTicket` is created.
  - **Repeat-Abuse Escalation**: If the user has `>= Settings.refund_abuse_max_count_30d` (default `3`) non-failed/non-rejected refunds in the past 30 days, even refunds <= ₹5,000.00 are escalated to `PENDING_HUMAN_APPROVAL`.
- **Signed Webhook Verification & Replay Protection**:
  - `POST /api/v1/refunds/{refund_id}/webhooks` requires `X-Refund-Webhook-Signature` verified with HMAC-SHA256 (`401 INVALID_WEBHOOK_SIGNATURE` on mismatch).
  - Deduplicates on `PaymentWebhook.event_id` (`replayed: true` without re-mutating balances).
  - Order/payment status updates to `REFUNDED` / `PARTIALLY_REFUNDED` ONLY upon verified `refund.succeeded` outcome; `refund.failed` records a failed `PaymentTransaction` without marking the order refunded.
