# Checkout State Machine

## 1. Allowed State Transitions

```mermaid
stateDiagram-v2
    [*] --> DRAFT: Create Session
    DRAFT --> VALIDATED: Live PG Price & Stock Validated
    DRAFT --> FAILED: Validation Error
    DRAFT --> CANCELLED: Shopper Cancel

    VALIDATED --> AWAITING_CONFIRMATION: Inventory Reserved & Snapshot Locked
    VALIDATED --> EXPIRED: Snapshot TTL Elapsed
    VALIDATED --> CANCELLED: Shopper Cancel

    AWAITING_CONFIRMATION --> CONFIRMED: Explicit USER Confirmation\n(Cart Version Match & Not Expired)
    AWAITING_CONFIRMATION --> EXPIRED: TTL Elapsed (Releases Holds)
    AWAITING_CONFIRMATION --> CANCELLED: Shopper Cancel (Releases Holds)

    CONFIRMED --> PAYMENT_PENDING: Sandbox Payment Attempt Created
    CONFIRMED --> FAILED: Payment Init Failure

    PAYMENT_PENDING --> PAID: payment.captured Webhook\n(Creates Single Order & Commits Stock)
    PAYMENT_PENDING --> FAILED: payment.failed Webhook\n(Releases Holds, No Order)
    PAYMENT_PENDING --> CANCELLED: Shopper Cancel (Releases Holds)
    PAYMENT_PENDING --> EXPIRED: Timeout (Releases Holds)

    PAID --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
    EXPIRED --> [*]
```

---

## 2. Transition Guardrails & Actors

| Transition | Permitted Actor | Guard Conditions | Side Effects |
| --- | --- | --- | --- |
| `DRAFT` → `VALIDATED` | `SYSTEM` | All items active, stock sufficient, coupon valid, total ≤ ₹1,00,000 | Snapshot totals computed in `Decimal` INR |
| `VALIDATED` → `AWAITING_CONFIRMATION` | `SYSTEM` | Row-locked `inventory.available_quantity >= qty` | `InventoryReservation(ACTIVE)` created with `expires_at` |
| `AWAITING_CONFIRMATION` → `CONFIRMED` | **`USER` ONLY** | `explicit_user_confirmation=True`, `actor="USER"`, `now < expires_at`, `cart.version == checkout.cart_version` | Locks `confirm_idempotency_key` |
| `CONFIRMED` → `PAYMENT_PENDING` | `SYSTEM` | Checkout `CONFIRMED` | Creates `Payment(provider='DEMO', status='INITIATED')` |
| `PAYMENT_PENDING` → `PAID` | `PAYMENT_WEBHOOK` | Unique webhook event, `checkout.order_id IS NULL` | Creates 1 `Order` from snapshot, commits reservations (`stock -= qty`), marks cart `CONVERTED` |
| `PAYMENT_PENDING` → `FAILED` | `PAYMENT_WEBHOOK` | Payment declined | Releases `ACTIVE` reservations, creates 0 orders |
| Any non-terminal → `CANCELLED` | `USER` | `status != 'PAID'` | Releases `ACTIVE` reservations |
| `AWAITING_CONFIRMATION` → `EXPIRED` | `SYSTEM` | `expires_at <= now` | Releases `ACTIVE` reservations as `EXPIRED` |
