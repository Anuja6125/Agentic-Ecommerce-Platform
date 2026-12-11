# Local Payment Sandbox Reference

> **IMPORTANT DISCLAIMER**: The payment layer implemented in Step 05 is a **LOCAL PAYMENT SANDBOX** (`LocalSandboxPaymentAdapter`, `provider='DEMO'`). **No live UPI, Razorpay, Cashfree, PhonePe, or NPCI integration is active.**

---

## 1. Provider-Independent Boundary

Defined in `backend/app/modules/payment_settlement/sandbox_adapter.py`:
- `PaymentGatewayAdapter` (`typing.Protocol`) defines `create_payment_attempt`, `compute_webhook_signature`, and `verify_webhook_signature`.
- Production PSP adapters (Razorpay / Cashfree / NPCI UPI Intent) will implement this exact `Protocol` in a future milestone without modifying `CheckoutExecutionService`.

---

## 2. Security & PCI/UPI Compliance Boundaries

- **Zero sensitive credential handling**: Request DTOs use Pydantic `extra="forbid"`, rejecting `upi_pin`, `card_number`, `cvv`, or raw card expiry fields with `422 VALIDATION_ERROR`.
- Only masked display hints (`upi_vpa_masked` e.g. `aa***@okhdfcbank`) and sandbox references (`SBX-PAY-...`) are persisted.
- Payment attempts are created **only after explicit human confirmation** (`CONFIRMED` → `PAYMENT_PENDING`).

---

## 3. Supported Sandbox Outcomes & Webhook Simulation

During `POST /api/v1/checkout/sessions/{checkout_id}/confirm`, callers can select `simulated_outcome`:
- `"SUCCESS"`: Creates sandbox payment attempt and immediately dispatches a signed `payment.captured` webhook → creates **1 order** atomically, deducts inventory, transitions checkout to `PAID`.
- `"PENDING"`: Leaves checkout in `PAYMENT_PENDING` and payment in `INITIATED` so callers or the Checkout UI can manually trigger `POST /api/v1/payments/sandbox/webhooks`.
- `"FAILED"`: Dispatches `payment.failed` → marks payment & checkout `FAILED`, releases all `ACTIVE` inventory reservations, creates **0 orders**.

### Sandbox Endpoints
- `POST /api/v1/payments/sandbox/webhooks` — Processes `payment.captured`, `payment.failed`, or `payment.pending`. Enforces `UNIQUE(payment_webhooks.event_id)` and checks `checkout.order_id` under `FOR UPDATE` row lock so replayed webhooks (same or different `event_id`) never create duplicate orders.
- `GET /api/v1/payments/sandbox/status/{payment_reference}` — Returns `sandbox_mode: true`, payment state, INR amount, and linked `order_id`/`order_number`.

---

## 4. Production Limitations (Explicitly Deferred)

1. Live PSP webhook HMAC verification with AWS Secrets Manager rotating keys.
2. Live UPI Intent / Collect VPA verification and RBI-compliant tokenization.
3. Automated T+2 multi-merchant split settlement disbursements (`settlement_records`) and live bank UTR reconciliation.
4. Asynchronous background job sweeper for expired reservations (currently reclaimed lazily under lock during validation and confirmation).
