# Universal Checkout Guardrails & Simulator Disclosures

Step 09 extends the Step 5 deterministic checkout engine while preserving every safety, ownership, idempotency, and confirmation guardrail.

## 1. Non-Negotiable Financial & AI Guardrails

1. **No LLM Calculation or Payment Authorization**:
   - All totals, GST, shipping, coupon discounts, and splits are computed in deterministic Python/PostgreSQL services using `Decimal`.
   - `POST /api/v1/checkout/sessions/{checkout_id}/confirm` strictly enforces `explicit_user_confirmation=True` and `confirmation_actor="USER"`; any `AGENT`/`LLM`/`SYSTEM` attempt fails with HTTP `403 GUARDRAIL_VIOLATION` and writes an `AuditLog` entry.
   - New Step 9 MCP tools (`preview_universal_cart`, `optimize_cart_coupons`) are strictly read-only (`mutating=False`).
2. **Stale Price & Stock Protection**:
   - `CheckoutValidationEngine` always reads live PostgreSQL prices and stock (never trusting frontend amounts).
   - Setting `strict_price_lock=True` turns any snapshot-vs-live drift into a blocking `STALE_PRICE_DETECTED` error until the shopper explicitly invokes `POST /api/v1/cart/{user_id}/refresh-prices`.
   - Time-bounded `inventory_reservations` lock stock with `SELECT ... FOR UPDATE` and release automatically on expiry, cancellation, or payment failure.
3. **Cart Version & Idempotency Locks**:
   - Cart mutations support `expected_cart_version` (`409` conflict) and `idempotency_key` (`cart_mutation_idempotency`).
   - Checkout creation, confirmation, and sandbox webhooks enforce unique idempotency keys (`checkout_sessions.idempotency_key`, `confirm_idempotency_key`, `payment_webhooks.event_id`) so replays create **zero** duplicate orders or coupon redemptions.
4. **Concurrent Coupon Redemption Protection**:
   - `confirm_checkout` and `payment.captured` lock `Coupon` rows in deterministic ID order via `SELECT ... FOR UPDATE` and verify `usage_limit` and `per_user_limit` atomically before committing `coupon_redemptions`.

## 2. Sandbox & Simulator Disclosures

- **Payments**: Uses `LocalSandboxPaymentAdapter` (`sandbox_mode=True`). Not connected to live UPI, NPCI, Razorpay, or Cashfree. Never collects or stores UPI PINs or raw card numbers.
- **Carrier Tracking & Merchant Fulfillment**: Uses local simulated shipments and optional `simulate_failed_merchant_id` for partial failure verification; not connected to live merchant ERPs or shipping carriers.
