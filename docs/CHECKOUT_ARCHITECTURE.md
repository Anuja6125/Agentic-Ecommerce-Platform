# Checkout Architecture

## 1. Core Architectural Invariant

**LLMs never calculate payable totals, mutate inventory directly, or authorize payments.**
All financial arithmetic (`Decimal` with `NUMERIC(12, 2)` in INR), stock locking, coupon validation, snapshot generation, and state transitions run strictly inside deterministic backend services (`backend/app/modules/guardrail_cart_ledger/`).

---

## 2. Component Architecture

```mermaid
flowchart TB
    UI["Next.js Checkout UI (/checkout)\n& AI Shopping Assistant (/)"] -->|"Read/Prepare Only"| Agents["LangGraph Checkout Assistant\n(validate_checkout / create_checkout_session)"]
    UI -->|"Explicit Shopper Confirm"| CheckoutAPI["FastAPI /api/v1/checkout/*"]
    Agents -->|"Blocked by Guardrail"| ConfirmGuard["Explicit USER Confirmation Guardrail"]
    CheckoutAPI --> Validator["CheckoutValidationEngine\n(Live PG Prices, Stock, GST, Coupons)"]
    CheckoutAPI --> Service["CheckoutExecutionService\n(State Machine + Row Locks + Reservations)"]
    Service --> PG[("PostgreSQL 16\ncheckout_sessions / inventory_reservations\ncheckout_state_events / orders / payments")]
    Service --> Sandbox["LocalSandboxPaymentAdapter\n(Simulated Only — No Live UPI/PSP)"]
    Sandbox -->|"Signed Webhook"| WebhookAPI["POST /api/v1/payments/sandbox/webhooks\n(Event Deduplication + Atomic Order Creation)"]
    WebhookAPI --> Service
```

---

## 3. Data Model Extensions (Migration `8fb0df5cbfa4`)

- **`checkout_sessions`**: Stores immutable `snapshot_json` (merchant groups, locked unit prices, GST breakup, delivery fees, shipping address, final INR payable), `cart_version` for stale-cart detection, `expires_at` TTL, unique `idempotency_key` & `confirm_idempotency_key`, and unique 1:1 `order_id`.
- **`inventory_reservations`**: Time-bounded `ACTIVE` holds tied to `checkout_session_id` and `inventory_id` (`status IN ('ACTIVE', 'COMMITTED', 'RELEASED', 'EXPIRED')`), ensuring expired holds are released automatically before revalidating stock.
- **`checkout_state_events`**: Append-only audit trail recording every state transition (`from_status`, `to_status`, `actor_type`, `idempotency_key`, `reason`).
- **`payments` (additive update)**: Added nullable `checkout_session_id` FK and allowed `order_id` to remain `NULL` while payment is `INITIATED`/`FAILED`, linking `order_id` atomically only upon verified payment capture.

---

## 4. Concurrency & Integrity Controls

1. **Deadlock-Free Row Locking**: Inventory rows are locked via `SELECT ... FOR UPDATE ORDER BY inventory.id ASC` during snapshot creation, reservation commit, and release.
2. **Stale Cart Protection**: Confirmation rejects any request where `cart.version != checkout.cart_version` (`409 Conflict`).
3. **Snapshot Expiry**: Confirmation rejects expired checkouts (`expires_at <= now()`), transitions them to `EXPIRED`, and releases reserved stock.
4. **Idempotency Keys**: Required on checkout creation, confirmation, and cancellation; webhook delivery deduplicates on both `payment_webhooks.event_id` (UNIQUE) and `checkout_sessions.order_id` (UNIQUE).
5. **Agent Confirmation Guardrail**: `confirm_checkout` tool and `POST /api/v1/checkout/sessions/{id}/confirm` reject any non-`USER` actor or `explicit_user_confirmation != true` with `422 GUARDRAIL_VIOLATION` and log `CHECKOUT_CONFIRMATION_BLOCKED` to `audit_logs`.
