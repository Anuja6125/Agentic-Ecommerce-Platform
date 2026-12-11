# Payment Ledger & Authenticated Webhook Security

## Immutable Payment Ledger (`payment_ledger_events`, Migration `019cecc5f5db`)

Every state transition and anomaly writes an append-only row to `payment_ledger_events` with a unique `idempotency_key`, `from_status`, `to_status`, `amount`, `currency`, `actor_type`, `actor_id`, and redacted `metadata_json`:
- `UPI_INTENT_INITIATED` / `UPI_COLLECT_INITIATED`
- `UPI_CLIENT_RETURN_CHECKED`
- `PAYMENT_PENDING` / `PAYMENT_CAPTURED` / `PAYMENT_FAILED` / `PAYMENT_EXPIRED` / `PAYMENT_CANCELLED`
- `WEBHOOK_AMOUNT_MISMATCH` / `WEBHOOK_CURRENCY_MISMATCH`
- `OUT_OF_ORDER_CALLBACK_IGNORED` / `CONTRADICTORY_CALLBACK_IGNORED` / `LATE_CAPTURE_CONFLICT`
- `REFUND_INITIATED_PROCESSING` / `REFUND_PENDING_HUMAN_APPROVAL` / `REFUND_SUCCEEDED` / `REFUND_FAILED`
- `SETTLEMENT_MATCHED`

## Webhook Security & Edge-Case Handling (`POST /api/v1/payments/webhooks/{provider}`)

1. **HMAC-SHA256 Verification**: Signature header (`X-Webhook-Signature` or `X-Razorpay-Signature`) is verified over exact raw request bytes using `hmac.compare_digest`. Invalid signatures return HTTP `401 INVALID_WEBHOOK_SIGNATURE` and log an `AuditLog`.
2. **Idempotent Replay Protection**: `payment_webhooks.event_id` has a PostgreSQL unique constraint; replayed webhooks return `duplicate_event=True`, `processing_status="IGNORED"`, and create zero duplicate captures or orders.
3. **Snapshot Amount & Currency Reconciliation**: Webhook `amount_inr` and `currency` are reconciled against both `payments` and the locked `checkout_sessions.total_amount`. Mismatches mark the webhook `FAILED` and NEVER capture payment.
4. **Delayed, Out-of-Order & Contradictory Callbacks**:
   - Late `payment.failed` or `payment.pending` after `CAPTURED` -> safely `IGNORED` (`out_of_order_or_contradictory=True`).
   - Delayed `payment.captured` after `EXPIRED` or `CANCELLED` -> flagged as `LATE_CAPTURE_CONFLICT` for Finance review; never silently creates an order on an expired checkout.
5. **No Secrets in Frontend**: Secret keys are never exposed to Next.js; the local simulator UI triggers server-signed sandbox webhooks via `POST /api/v1/payments/upi/{payment_reference}/simulate-webhook` (`local_sandbox` only).
