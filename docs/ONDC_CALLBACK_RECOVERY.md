# ONDC Callback Reliability, Retries & Dead-Letter Recovery

## Reliability Mechanisms

1. **Bounded Exponential Backoff Retries**
   - Transient seller timeouts (`SimulatedSellerTimeoutError`, `httpx.TimeoutException`) during outbound `select`, `init`, `confirm`, `status`, `cancel`, and `update` calls are retried up to `ONDC_MAX_RETRIES` times with bounded exponential backoff.
   - Upon retry exhaustion, the connector records both an `OndcProtocolMessage(ack_status="TIMEOUT", retry_count=N)` and an `OndcDeadLetter(reason_code="SELLER_TIMEOUT", retry_attempts=N)`.
   - In multi-seller flows, a single seller timeout transitions the transaction to `PARTIALLY_FAILED` rather than silently corrupting successful sellers.
2. **Idempotency & Callback Replay Protection**
   - Every inbound callback is keyed by `cb:{transaction_id}:{action}:{bpp_id}:{message_id}` (enforced via PostgreSQL unique index on `ondc_protocol_messages.idempotency_key`).
   - Replaying `on_confirm` returns an idempotent `ACK`, logs `ONDC_CALLBACK_REPLAY_IGNORED` in `audit_logs`, and creates **zero duplicate `Order`, `Payment`, or `MerchantFulfillmentGroup` records** (further guarded by unique `orders.idempotency_key = "ondc-order:{tx_id}"` and `uq_mfg_order_merchant`).
   - Replaying `POST /api/v1/ondc/confirm` with the same `idempotency_key` returns `idempotent_replay=True` with the existing order ID.
3. **Dead-Letter Queue (`ondc_dead_letters`)**
   - Captures all rejected or failed protocol interactions with structured `reason_code`:
     - `SCHEMA_VALIDATION_FAILED`
     - `ACTION_MISMATCH`
     - `TIMESTAMP_SKEW_EXCEEDED`
     - `INVALID_SIGNATURE` / `MISSING_SIGNATURE` / `SIGNATURE_EXPIRED`
     - `OUT_OF_ORDER_CALLBACK`
     - `SELLER_TIMEOUT`
   - Operators inspect unresolved dead letters via `GET /api/v1/ondc/dead-letters?transaction_id=...` or in the `/ondc` UI.
4. **Live Revalidation Before Confirmation**
   - Even after `on_select` and `on_init`, `POST /api/v1/ondc/confirm` deterministically re-queries live PostgreSQL `ProductPrice` and `Inventory`. Any price drift or stock depletion blocks order confirmation with HTTP `409 ONDC_STATE_ERROR` rather than charging a stale total.
